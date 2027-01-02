# CLI Reference

This is the complete reference for the `degiro-connector` CLI.

**Scope**

- **Covers:** configuration files, environment variables, flags, commands, output formats, allowlists, and exit codes.
- **Does not cover:** the Python APIs (see the [Trading](../trading/README.md) and [Quotecast](../quotecast/README.md) references).

## Table of Contents

- [1. Configuration Files](#1-configuration-files)
- [2. Environment Variables](#2-environment-variables)
- [3. Global & Namespace-Scoped Parameters](#3-global--namespace-scoped-parameters)
  - [3.1. Root (Shared) Parameters](#31-root-shared-parameters)
  - [3.2. Trading-Scoped Parameters](#32-trading-scoped-parameters)
  - [3.3. Quotecast-Scoped Parameters](#33-quotecast-scoped-parameters)
- [4. Full Command Reference](#4-full-command-reference)
  - [4.1. Config, Auth & Schema](#41-config-auth--schema)
  - [4.2. `account`](#42-account)
  - [4.3. `portfolio`](#43-portfolio)
  - [4.4. `orders`](#44-orders)
  - [4.5. `products`](#45-products)
  - [4.6. `company`](#46-company)
  - [4.7. `news`](#47-news)
  - [4.8. `favorites`](#48-favorites)
  - [4.9. `notes`](#49-notes)
  - [4.10. `securities-lending`](#410-securities-lending)
  - [4.11. `quotecast` Namespace (`degiro-connector quotecast`)](#411-quotecast-namespace-degiro-connector-quotecast)
- [5. Output Formats, JMESPath Queries & Presets](#5-output-formats-jmespath-queries--presets)
- [6. Safety Allowlists, JSON Input & Exit Codes](#6-safety-allowlists-json-input--exit-codes)
  - [6.1. Safety Allowlists](#61-safety-allowlists)
  - [6.2. JSON Input](#62-json-input)
  - [6.3. Exit Codes](#63-exit-codes)

## 1. Configuration Files

This section describes the files the CLI saves, which user they belong to, and how to manage them.

The CLI stores its configuration and session state under `$XDG_CONFIG_HOME/degiro-connector/`.

By default this resolves to `~/.config/degiro-connector/` with mode `0700`:

| File | Mode | Secret? | Purpose |
|:-|:-|:-|:-|
| `config.json` | `0644` | No | Non-secret CLI defaults:<br>`timeout`, `pretty_json`, `rich_help`, `allowlist`,<br>`output`, `csv_delimiter`, `auto_login` |
| `query_presets.json` | `0644` | No | Optional user-defined per-command JMESPath query presets |
| `credentials.json` | `0600` | Yes | Optional saved `Credentials` JSON<br>(unknown keys ignored on import) |
| `device.json` | `0600` | Yes | `RememberedDevice` trust tokens (~30-day TTL)<br>to skip in-app approval, and the username they belong to |
| `session.json` | `0600` | Yes | Active `TradingSession` and the username it belongs to<br>Saved by `trading config-setup` / `trading auth login`<br>Deleted by `trading auth logout` |
| `quotecast.json` | `0600` | Yes | Optional saved Quotecast `user_token` for `degiro-connector quotecast`<br>Not deleted by `trading auth logout` |

`device.json` and `session.json` are only used for the user they belong to:

- The active credentials are `DEGIRO_USERNAME` / `DEGIRO_PASSWORD`, else `credentials.json`.
- When they name another user, both files are ignored with a note on `stderr`, and the command logs in as the active user.
- A file that does not name its user is taken to belong to `credentials.json`.

  This happens with files from an older version, or from `config-setup --session-id`.
- `trading auth logout` always ends the saved session.

Both namespaces manage these files with the same three commands:

| Command | What it does |
|:-|:-|
| `config-setup` | Saves the secrets of the namespace and the settings of `config.json`.<br>Asks for each value when run without flags |
| `config-show` | Shows each setting and secret (masked) with its source: `cli`, `env`, `file`, `default`, or `none` |
| `config-clear` | Deletes the secrets of the namespace.<br>Keeps `config.json`, which both namespaces use, unless you add `--all` |

When `config.json` is invalid, commands exit with code `2` and name the file, except `config-setup` and `config-clear`:

- `config-setup` changes only the settings you give it, and says what is still invalid.

  An invalid `allowlist` is never replaced by the default on its own.
- A name that no namespace knows, such as a typo, stops `trading` commands.

  `quotecast` commands warn and ignore it, and also ignore the value of `allowlist` and `auto_login`.
- A file that is not valid JSON is only replaced by `trading config-setup` without flags, after asking.

## 2. Environment Variables

This section explains how to set CLI defaults and login secrets with environment variables:

- **Flags:** most have an environment variable, listed next to them in [section 3](#3-global--namespace-scoped-parameters).
- **Booleans:** take `true` or `false`.
- **Login secrets:** have no global flag, but can be set with these variables:

| Environment Variable | Purpose |
|:-|:-|
| `DEGIRO_USERNAME` | Login username |
| `DEGIRO_PASSWORD` | Login password |
| `DEGIRO_TOTP_SECRET` | Base32 TOTP secret for unattended 2FA login |
| `DEGIRO_ONE_TIME_PASSWORD` | Single-use 6-digit OTP code<br>(takes precedence over `DEGIRO_TOTP_SECRET`) |

When a value is set in several places, the first one wins:

- **Settings precedence:** CLI flags → `DEGIRO_*` environment variables → `config.json` → built-in defaults.
- **Session precedence:** `--session-id` / `DEGIRO_SESSION_ID` → `session.json` → live login.

  Live login uses `DEGIRO_USERNAME` / `DEGIRO_PASSWORD` or `credentials.json`.

  When `device.json` is present, it is attached automatically during live login.

> [!CAUTION]
> There are intentionally **no `--password` or `--totp-secret` CLI flags** so secrets never leak into shell history or process listings.
>
> Use interactive `trading config-setup` / `trading auth login` prompts, `DEGIRO_*` environment variables, or `credentials.json` (`0600`).
>
> The CLI warns on `stderr` if any secret file has permissions wider than `0600`.

## 3. Global & Namespace-Scoped Parameters

This section lists the flags in three groups: shared by both namespaces, Trading only, and Quotecast only.

Passing a flag under the wrong namespace exits with code `2`.

### 3.1. Root (Shared) Parameters

These parameters work with both namespaces:

| Parameter | Environment variable | Default | Description |
|:-|:-|:-|:-|
| `--output` | `DEGIRO_OUTPUT` | `table` | Output format: `table`, `json`, or `csv` |
| `--query` | — | — | Custom JMESPath expression applied to JSON output<br>(mutually exclusive with `--query-preset`) |
| `--query-preset` | — | — | Named JMESPath query preset for the command<br>(e.g. `portfolio`, `summary`, `price`, `ohlc`) |
| `--query-presets-file` | `DEGIRO_QUERY_PRESETS_FILE` | `<config_dir>/query_presets.json` | Optional user JMESPath presets JSON file |
| `--columns` | — | — | Comma-separated column names to select/reorder in tabular output |
| `--csv-delimiter` | `DEGIRO_CSV_DELIMITER` | `,` | Single-character CSV delimiter<br>(supports `;`, `tab`, `\t`) |
| `--no-header` | — | `False` | Omit header row in CSV and table output |
| `--pretty-json` / `--no-pretty-json` | `DEGIRO_PRETTY_JSON` | `True` | Pretty-print or compact JSON output |
| `--rich-help` / `--no-rich-help` | `DEGIRO_RICH_HELP` | `True` | Rich styling for `--help` and terminal tables<br>(auto-disabled when piped) |
| `--out` | — | `stdout` | Write output to a file path instead of `stdout` |
| `--json` | — | — | Pass command arguments as JSON<br>(inline string, `@file.json`, or `-` for `stdin`) |
| `--config-dir` | `DEGIRO_CONFIG_DIR` | `~/.config/degiro-connector` | Override base config directory |
| `--config` | `DEGIRO_CONFIG_FILE` | `<config_dir>/config.json` | Override non-secret CLI defaults file |
| `--timeout` | `DEGIRO_TIMEOUT` | `30.0` | HTTP request timeout in seconds |

### 3.2. Trading-Scoped Parameters

These parameters are valid only under `degiro-connector trading ...`:

| Parameter | Environment variable | Default | Description |
|:-|:-|:-|:-|
| `--auto-login` / `--no-auto-login` | `DEGIRO_AUTO_LOGIN` | `True` | Automatically log in and save `session.json`<br>when no active session exists. An expired saved session is<br>renewed and reads are retried; other commands must be run again |
| `--allowlist` | `DEGIRO_ALLOWLIST` | `all` | Comma-separated client-side operation allowlist preset(s)<br>(does not cover `company get-company-logo`, a public download) |
| `--credentials-file` | `DEGIRO_CREDENTIALS_FILE` | `<config_dir>/credentials.json` | Override saved credentials file |
| `--device-file` | `DEGIRO_DEVICE_FILE` | `<config_dir>/device.json` | Override remembered device file |
| `--session-file` | `DEGIRO_SESSION_FILE` | `<config_dir>/session.json` | Override active session file |
| `--session-id` | `DEGIRO_SESSION_ID` | — | Explicit `TradingSession.session_id` |
| `--int-account` | `DEGIRO_INT_ACCOUNT` | — | Explicit DEGIRO `int_account` |

### 3.3. Quotecast-Scoped Parameters

These parameters are valid only under `degiro-connector quotecast ...`:

| Parameter | Environment variable | Default | Description |
|:-|:-|:-|:-|
| `--user-token` | `DEGIRO_USER_TOKEN` | — | Numeric DEGIRO `user_token`<br>(the flag and the variable override `quotecast.json`) |
| `--quotecast-file` | `DEGIRO_QUOTECAST_FILE` | `<config_dir>/quotecast.json` | Override saved Quotecast token file |

## 4. Full Command Reference

This section lists every command with its parameters, using these conventions:

- **Prefix:** Trading commands (sections 4.1–4.10) are written without their `degiro-connector trading` prefix.
- **Optional parameters:** are suffixed with `?`.
- **Details:** run `degiro-connector <namespace> <command> --help` for option types, enum values, and defaults.

### 4.1. Config, Auth & Schema

These commands set up the CLI, manage the session, and print JSON Schemas:

| Command | Parameters |
|:-|:-|
| `config-setup` | `--timeout?`, `--pretty-json?`, `--rich-help?`, `--allowlist?`,<br>`--output?`, `--csv-delimiter?`, `--auto-login?`, `--username?`,<br>`--import-credentials?`, `--remember-device?`,<br>`--login?`, `--session-id?`, `--int-account?`, `--wait-in-app?` |
| `config-show` | — |
| `config-clear` | `--credentials?`, `--device?`, `--session?`, `--all?`<br>*(without flags: credentials, device and session)*<br>*(`--all` adds `config.json`, which resets the allowlist to `all`)*<br>*(the session stays open at DEGIRO: to end it, use `auth logout` instead of `--session`)* |
| `auth login` | `--username?`, `--otp?`, `--wait-in-app?`,<br>`--no-save?`, `--print-env?`<br>*(`--print-env` rejects `--out`, `--output`, `--query`, `--query-preset`, `--columns`)* |
| `auth status` | `--verify?` |
| `auth logout` | — |
| `schema` | `[target]`<br>*(optional command path, e.g. `account.get-update` or `orders.check.limit`)* |

Common setup and session commands:

```bash
# Non-interactive setup + login
degiro-connector trading config-setup --import-credentials credentials.json --remember-device
degiro-connector trading auth login

# Show each setting and secret (masked) with its source, and the session status
degiro-connector trading config-show
degiro-connector trading auth status --verify

# End the active session (deletes session.json only; keeps config/credentials/device)
degiro-connector trading auth logout

# Delete the saved credentials, device and session (keeps config.json)
degiro-connector trading config-clear
```

### 4.2. `account`

These commands read your account details, cash overview, reports, and live portfolio state:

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

These commands read how your portfolio performed, and the transactions behind it:

| Command | Parameters |
|:-|:-|
| `portfolio get-value` | `--period` |
| `portfolio get-return` | `--period` |
| `portfolio get-transactions-history` | `--from-date`, `--to-date`,<br>`--group-transactions-by-order?` |

### 4.4. `orders`

These commands check, place, change, and cancel orders, or read their history.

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

These commands search products by type, or look them up by ID:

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

These commands read company fundamentals by ISIN, or download a logo without logging in:

| Command | Parameters | Auth |
|:-|:-|:-|
| `company get-profile` | `--product-isin` | Yes |
| `company get-ratios` | `--product-isin` | Yes |
| `company get-financial-statements` | `--product-isin` | Yes |
| `company get-estimates-summaries` | `--product-isin` | Yes |
| `company get-company-logo` | `--product-isin`, `--request-timeout?`<br>*(requires `--out`)* | No |
| `company get-company-logo-url` | `--product-isin` | No |

### 4.7. `news`

These commands read the latest news, company news, and the economic calendar:

| Command | Parameters |
|:-|:-|
| `news get-agenda` | `--calendar-type`, `--start-date`, `--end-date`, `--isin?`,<br>`--classifications?`, `--company-name?`, `--countries?`, `--units?`,<br>`--limit?`, `--offset?`, `--sort-column?`, `--sort-type?` |
| `news get-by-company` | `--isin`, `--limit?`, `--offset?`, `--languages` |
| `news get-latest` | `--languages`, `--limit`, `--offset` |
| `news get-top-preview` | `--limit?`, `--category?`, `--product-list?` |

### 4.8. `favorites`

These commands manage your watchlists and the products in them:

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

These commands manage your personal notes on a product:

| Command | Parameters |
|:-|:-|
| `notes get` | `--product-id` |
| `notes create` | `--product-id`, `--text` |
| `notes edit` | `--note-id`, `--text` |
| `notes delete` | `--note-id` |

### 4.10. `securities-lending`

These commands read your securities lending status and reports:

| Command | Parameters |
|:-|:-|
| `securities-lending get-status` | — |
| `securities-lending get-report-date` | — |
| `securities-lending get-report-snapshot` | `--date?` |

### 4.11. `quotecast` Namespace (`degiro-connector quotecast`)

This section lists the `quotecast` commands, which differ from the Trading ones in three ways:

- **Parameters:** they accept the [root parameters](#31-root-shared-parameters) and [their own](#33-quotecast-scoped-parameters), but no Trading flag.
- **Authentication:** they use only your numeric `user_token`, with no Trading API fallback.
- **Token order:** `--user-token` → `DEGIRO_USER_TOKEN` → `quotecast.json`.

Retrieve your `user_token` via the Trading CLI and save it once:

```bash
degiro-connector trading account get-client-details --output json --query "data.id"
# Interactive masked prompt (recommended; avoids shell history / ps exposure):
degiro-connector quotecast config-setup
# Or pass via environment variable:
# export DEGIRO_USER_TOKEN=<TOKEN>
```

| Command | Parameters |
|:-|:-|
| `degiro-connector quotecast config-setup` | `--user-token?`, `--timeout?`, `--pretty-json?`, `--rich-help?`,<br>`--output?`, `--csv-delimiter?`, `--quotecast-file?`<br>*(without flags: asks for each value, with a masked token prompt)* |
| `degiro-connector quotecast config-show` | `--user-token?`, `--quotecast-file?` *(masks token as `***`)* |
| `degiro-connector quotecast config-clear` | `--all?` *(also deletes `config.json`)*, `--quotecast-file?` |
| `degiro-connector quotecast schema` | `[target]` *(`chart`, `quote`, or `stream`)* |
| `degiro-connector quotecast chart` | `--issue-id?` *(repeatable)*, `--kind?` *(default: `info`, `price`, `ohlc`, `volume`)*,<br>`--prefix?`, `--series?` *(repeatable)*,<br>`--period?` *(`P1D`)*, `--resolution?` *(`PT60M`)*, `--culture?` *(`fr-FR`)*, `--tz?` *(`Europe/Paris`)*,<br>`--extra-param?` *(repeatable `key=value`)* |
| `degiro-connector quotecast quote` | `--vwd-id?` *(repeatable; never comma-split)*, `--metric?` *(repeatable, case-insensitive)*,<br>`--subscribe?` *(repeatable `VWD_ID=Metric1,Metric2`)*,<br>`--source-tz?`, `--polls?`, `--max-heartbeats?` |
| `degiro-connector quotecast stream` | `--vwd-id?` *(repeatable; never comma-split)*, `--metric?` *(repeatable, case-insensitive)*,<br>`--subscribe?` *(repeatable `VWD_ID=Metric1,Metric2`)*,<br>`--mode?` *(`snapshot` \| `batch`)*, `--source-tz?`, `--max-batches?`, `--duration?`,<br>`--auto-reconnect?` / `--no-auto-reconnect?`, `--max-reconnects?`,<br>`--include-heartbeats?`, `--evict-on-unsubscribe?` / `--no-evict-on-unsubscribe?`, `--live?` / `--no-live?` |

`quotecast stream` applies `--query`, `--query-preset`, and `--columns` to the rows of each batch.

This includes the row that `--include-heartbeats` emits before the first quote.

Known `--series` selectors for `quotecast chart` *(any other raw VWD selector string is also passed through via `RawSeriesSpec`)*:

| Kind | `issueid` prefix | `vwdkey` prefix |
|:-|:-|:-|
| `info` | `issueid:<id>` | `vwdkey:<id>` |
| `price` | `price:issueid:<id>` | `price:vwdkey:<id>` |
| `ohlc` | `ohlc:issueid:<id>` | `ohlc:vwdkey:<id>` |
| `volume` | `volume:issueid:<id>` | `volume:vwdkey:<id>` |

Examples:

```bash
# Default multi-series chart (info, price, ohlc, volume; P1D, PT60M, fr-FR, Europe/Paris)
degiro-connector quotecast chart --issue-id 360148977

# Single-series OHLC chart (auto-selects its preset for table/CSV)
degiro-connector quotecast chart --issue-id 360148977 --kind ohlc

# Drill into one series from a multi-series chart (or use --output json)
degiro-connector quotecast chart --issue-id 360148977 --query-preset price

# Multi-instrument price chart (includes series_id column automatically)
degiro-connector quotecast chart --issue-id 360148977 --issue-id 360015751 --kind price

# Raw VWD series selectors (mix prefixes and kinds in one request)
degiro-connector --output json quotecast chart \
  --series issueid:360148977 \
  --series price:vwdkey:AAPL.BATS,E \
  --series volume:vwdkey:AAPL.BATS,E

# One-shot real-time quote snapshot (commas in vwd_id are preserved)
degiro-connector quotecast quote --vwd-id AAPL.BATS,E --metric LastPrice --metric bid-price

# Heterogeneous per-instrument subscriptions without --json
degiro-connector quotecast quote \
  --subscribe AAPL.BATS,E=LastPrice,BidPrice \
  --subscribe 360015751=LastPrice,HighPrice

# Continuous stream (emits newline-delimited JSON / NDJSON with --output json)
degiro-connector --output json quotecast stream --vwd-id AAPL.BATS,E --duration 10 | jq .
```

## 5. Output Formats, JMESPath Queries & Presets

This section explains how to choose an output format, filter the output, and save filters as presets.

```bash
degiro-connector trading account get-update \
  --request-list '[{"option":"portfolio"},{"option":"cashFunds"}]' \
  --query-preset portfolio

degiro-connector --output csv --csv-delimiter ';' --out transactions.csv \
  trading portfolio get-transactions-history \
  --from-date 2026-01-01 --to-date 2026-03-31
```

These flags control the output:

- **`--output table`** *(default)*: Styled Rich table in interactive terminals.

  Falls back to plain ASCII (zero ANSI codes) when piped, redirected with `--out`, or run with `--no-rich-help`.
- **`--output json`**: Pydantic-serialized JSON for scripts, `jq`, and pipelines.
- **`--output csv`**: RFC 4180 UTF-8 CSV (`\n` line endings).

  Single objects render vertically as `field,value` (use `--query "[@]"` for a 1-row horizontal CSV).
- **`--query <expr>`**: Custom JMESPath expression applied to the command's JSON output.

  Includes an `entries(obj)` helper that converts any JSON object into `[{"key": k, "value": v}, ...]` rows.

  Mutually exclusive with `--query-preset`; composes with `--columns`.

<details>
<summary>Special output types (<code>schema</code>, <code>Report</code>, <code>CompanyLogo</code>)</summary>

| Command / Type | Default Behavior & Restrictions |
|:-|:-|
| `<namespace> schema <command>` | Emits Pydantic JSON Schema as JSON by default unless `--output` is passed.<br>`trading schema` or `quotecast schema` with no target defaults to a table. |
| `Report`<br>(`account get-account-report`,<br>`account get-position-report`) | `--format csv` reports render as a table by default.<br>They support `--output table\|csv\|json`, `--columns`, and `--csv-delimiter`.<br>Binary (`pdf`, `xls`) reports require `--out <path>` (suggesting `.xlsx` when `xls` is XLSX/ZIP).<br>They reject explicit `--output` or `--columns` with exit code `2`.<br>`html` reports write raw text and reject explicit `--output` or `--columns`.<br>`--query` and `--query-preset` are rejected on all `Report` formats with exit code `2`. |
| `CompanyLogo`<br>(`company get-company-logo`) | Requires `--out <path>` and writes raw image bytes by default.<br>Rejects explicit `--output`, `--query`, `--query-preset`, and `--columns`. |

</details>

Table and CSV output depend on the command:

- **With a built-in preset:** it is applied automatically on `--output table|csv` (or explicitly via `--query-preset <name>`).
- **Without one:** single-collection payloads are auto-unwrapped, or rendered as key/value tables.

These commands have built-in presets:

| Command / Pattern | Built-In Presets (`*` = default for `table`/`csv`) |
|:-|:-|
| `account.get-update` | `portfolio`, `portfolio-full`, `orders`, `historical-orders`,<br>`cash-funds`, `total-portfolio`, `transactions`, `alerts`<br>*(auto-selected when one section is populated; requires `--query-preset` when multiple are populated)* |
| `account.get-overview` | `summary*`, `full` |
| `products.search.*` | `summary*`, `full` |
| `products.get-info` | `summary*`, `full` |
| `portfolio.get-transactions-history` | `summary*`, `full` |
| `orders.get-history` | `summary*`, `full` |
| `favorites.get` | `summary*`, `full` |
| `notes.get` | `summary*`, `full` |
| `news.get-by-company` | `summary*`, `full` |
| `news.get-latest` | `summary*`, `full` |
| `news.get-agenda` | `summary*` |
| `quotecast.chart` | `series`, `price`, `volume`, `ohlc`, `info`, `raw`<br>*(auto-selected for single series, or homogeneous multi-instrument*<br>*`price`/`volume`/`ohlc` with `series_id`;*<br>*defaults to `series` overview for mixed series)* |

Add or override presets per command (or wildcard like `"products.search.*"`) in `~/.config/degiro-connector/query_presets.json`.

Inspect all resolved presets with `degiro-connector trading schema <command>` or `degiro-connector quotecast schema <command>`:

```json
{
  "account.get-update": {
    "my-positions": {
      "description": "Non-zero positions with break-even price",
      "query": "portfolio.items[?size > `0`].{id: id, size: size, value: value, be: break_even_price}"
    }
  }
}
```

## 6. Safety Allowlists, JSON Input & Exit Codes

This section covers three features for scripts and automation: allowlists, JSON input, and exit codes.

### 6.1. Safety Allowlists

An allowlist limits which operations the CLI can send to DEGIRO:

- **How to set it:** pass `--allowlist` on `degiro-connector trading`, or set `DEGIRO_ALLOWLIST` / `config.json`.
- **How to combine presets:** use commas (for example, `--allowlist read,order-check`).
- **How it works:** the client-side `GuardedTransport` blocks the call (see [Operation Allowlists](../trading/README.md#132-operation-allowlists)).

These presets are available:

| Preset | Allowed Operations |
|:-|:-|
| `all` *(default)* | All operations (no guard) |
| `read-only` / `read` | `READ_ONLY` |
| `order-check` | `ORDER_CHECK_OPERATIONS` (`orders check`) |
| `workspace-write` | `WORKSPACE_WRITE_OPERATIONS` (favorites & notes writes) |
| `trade` | `TRADE_OPERATIONS` (`orders confirm`, `update`, `delete`) |
| `no-trades` | `ALL_OPERATIONS - TRADE_OPERATIONS` |

### 6.2. JSON Input

Scripts and LLM tools can pass structured arguments with `--json`, and inspect the expected JSON Schemas with `schema`:

```bash
degiro-connector trading schema
degiro-connector trading schema orders.check.limit
degiro-connector quotecast schema chart
degiro-connector --json '{"from_date":"2026-01-01","to_date":"2026-03-31"}' trading account get-overview
echo '{"product_ids":[331868,846772]}' | degiro-connector --json - trading products get-info
```

### 6.3. Exit Codes

Each exit code identifies a type of failure, and all errors are written to `stderr`, never `stdout`:

| Code | Meaning |
|:-|:-|
| `0` | Success |
| `1` | General `DeGiroError` or unexpected error |
| `2` | CLI usage error, Pydantic validation error,<br>`OutputFormatError`, JSON parse error, or missing `[cli]` extra |
| `3` | `DeGiroAuthError`<br>(missing/expired session, 2FA or in-app approval required, login failure) |
| `4` | `OperationNotAllowedError` (blocked by active `--allowlist` guard) |
| `5` | A state-changing command (e.g. `orders confirm`) succeeded, but its output failed.<br>The result is on `stderr`; do not repeat the command. |
| `130` | Interrupted by `SIGINT` / `KeyboardInterrupt` |
