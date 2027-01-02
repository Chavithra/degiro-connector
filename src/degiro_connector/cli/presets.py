"""Built-in and user-defined JMESPath query presets per CLI command."""

from __future__ import annotations

from collections.abc import Callable
import fnmatch
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from degiro_connector.cli.files import load_json_dict
from degiro_connector.cli.query import OutputFormatError, compile_query


class QueryPreset(BaseModel):
    """Declarative named JMESPath query preset for a CLI command."""

    model_config = ConfigDict(extra="forbid")

    name: str
    query: str
    description: str = ""
    columns: list[str] | None = Field(default=None, min_length=1)
    default: bool = False

    @field_validator("query")
    @classmethod
    def _validate_query(cls, value: str) -> str:
        compile_query(value, label="JMESPath")
        return value.strip()


_SNAPSHOT_SECTION_TO_PRESET: dict[str, str] = {
    "portfolio": "portfolio",
    "orders": "orders",
    "historical_orders": "historical-orders",
    "cash_funds": "cash-funds",
    "total_portfolio": "total-portfolio",
    "transactions": "transactions",
    "alerts": "alerts",
}


def _config_preset(*, secrets: dict[str, str], files: tuple[str, ...]) -> QueryPreset:
    """Show settings, then *secrets* (name to ``section.field``), then *files*."""
    rows = [
        f"{{name: '{name}', value: {field}, "
        f"source: {field.split('.')[0]}.active_source}}"
        for name, field in secrets.items()
    ]
    rows += [
        f"{{name: '{name}', value: {name}.path}}"
        for name in ("config_file", "query_presets_file", *files)
    ]
    return QueryPreset(
        name="values",
        description="One row per setting, secret and file, with its source.",
        query=(
            "[entries(settings)[].{name: key, value: value.value, "
            f"source: value.source}}, [{', '.join(rows)}]][]"
        ),
        columns=["name", "value", "source"],
        default=True,
    )


BUILTIN_PRESETS: dict[str, list[QueryPreset]] = {
    "config-show": [
        _config_preset(
            secrets={
                "username": "credentials_file.username",
                "password": "credentials_file.password",
                "totp_secret_key": "credentials_file.totp_secret_key",
                "device": "device_file.device_id",
                "session_id": "session_file.session_id",
            },
            files=("credentials_file", "device_file", "session_file"),
        )
    ],
    "quotecast.config-show": [
        _config_preset(
            secrets={"user_token": "quotecast_file.user_token"},
            files=("quotecast_file",),
        )
    ],
    "account.get-update": [
        QueryPreset(
            name="portfolio",
            description="Compact open positions table.",
            query=(
                "portfolio.items[*].{"
                "id: id, type: position_type, size: size, price: price, "
                "value: value, break_even: break_even_price, "
                "pl_base: pl_base, today_pl: today_pl_base}"
            ),
        ),
        QueryPreset(
            name="portfolio-full",
            description="All PositionRow fields from portfolio.items.",
            query="portfolio.items",
        ),
        QueryPreset(
            name="orders",
            description="Active orders table.",
            query=(
                "orders.items[*].{"
                "id: id, date: date, product_id: product_id, product: product, "
                "side: buysell, size: size, price: price, stop_price: stop_price, "
                "currency: currency, type: order_type}"
            ),
        ),
        QueryPreset(
            name="historical-orders",
            description="Recent historical orders table.",
            query=(
                "historical_orders.items[*].{"
                "id: id, date: date, product_id: product_id, product: product, "
                "side: buysell, size: size, price: price, stop_price: stop_price, "
                "currency: currency, type: order_type}"
            ),
        ),
        QueryPreset(
            name="cash-funds",
            description="Cash balances by currency.",
            query=(
                "cash_funds.items[*].{" "id: id, currency: currency_code, value: value}"
            ),
        ),
        QueryPreset(
            name="total-portfolio",
            description="Account summary key-value fields.",
            query="total_portfolio.values",
        ),
        QueryPreset(
            name="transactions",
            description="Snapshot transactions rows.",
            query="transactions.items",
        ),
        QueryPreset(
            name="alerts",
            description="Snapshot alerts rows.",
            query="alerts.items",
        ),
    ],
    "account.get-overview": [
        QueryPreset(
            name="summary",
            description="Compact cash movements table.",
            query=(
                "cash_movements[*].{"
                "id: id, date: date, type: type, product_id: product_id, "
                "currency: currency, change: change, description: description}"
            ),
            default=True,
        ),
        QueryPreset(
            name="full",
            description="All CashMovements fields.",
            query="cash_movements",
        ),
    ],
    "products.search.*": [
        QueryPreset(
            name="summary",
            description="Compact product search results.",
            query=(
                "products[*].{"
                "id: id, name: name, symbol: symbol, isin: isin, "
                "currency: currency, type: productType || product_type, "
                "close_price: closePrice || close_price, "
                "exchange_id: exchangeId || exchange_id}"
            ),
            default=True,
        ),
        QueryPreset(
            name="full",
            description="All raw product search fields.",
            query="products",
        ),
    ],
    "products.get-info": [
        QueryPreset(
            name="summary",
            description="Compact ProductItem table.",
            query=(
                "data.*.{"
                "id: id, name: name, symbol: symbol, isin: isin, "
                "currency: currency, type: product_type, "
                "close_price: close_price, exchange_id: exchange_id, "
                "tradable: tradable}"
            ),
            default=True,
        ),
        QueryPreset(
            name="full",
            description="All ProductItem fields.",
            query="data.*",
        ),
    ],
    "portfolio.get-transactions-history": [
        QueryPreset(
            name="summary",
            description="Compact transactions history table.",
            query=(
                "data[*].{"
                "id: id, date: date, product_id: product_id, side: buysell, "
                "quantity: quantity, price: price, total: total, "
                "fee_base: total_fees_in_base_currency, "
                "total_base: total_plus_all_fees_in_base_currency}"
            ),
            default=True,
        ),
        QueryPreset(
            name="full",
            description="All transaction history fields.",
            query="data",
        ),
    ],
    "orders.get-history": [
        QueryPreset(
            name="summary",
            description="Compact order history table.",
            query=(
                "data[*].{"
                "order_id: order_id, created: created, product_id: product_id, "
                "side: buysell, size: size, traded: total_traded_size, "
                "price: price, stop_price: stop_price, status: status, "
                "active: active}"
            ),
            default=True,
        ),
        QueryPreset(
            name="full",
            description="All order history fields.",
            query="data",
        ),
    ],
    "favorites.get": [
        QueryPreset(
            name="summary",
            description="Favorite watchlists summary.",
            query=(
                "data[*].{"
                "id: id, name: name, is_default: is_default, "
                "product_ids: product_ids}"
            ),
            default=True,
        ),
        QueryPreset(
            name="full",
            description="All favorite watchlist fields.",
            query="data",
        ),
    ],
    "notes.get": [
        QueryPreset(
            name="summary",
            description="Product notes summary.",
            query=(
                "data[*].{"
                "id: id, product_id: product_id, "
                "stamp_modified: stamp_modified, text: text}"
            ),
            default=True,
        ),
        QueryPreset(
            name="full",
            description="All product note fields.",
            query="data",
        ),
    ],
    "news.get-by-company": [
        QueryPreset(
            name="summary",
            description="Compact company news headlines.",
            query=(
                "items[*].{"
                "id: id, date: date, source: source, "
                "language: language, title: title}"
            ),
            default=True,
        ),
        QueryPreset(
            name="full",
            description="All company news fields.",
            query="items",
        ),
    ],
    "news.get-latest": [
        QueryPreset(
            name="summary",
            description="Compact latest news headlines.",
            query=("items[*].{" "id: id, date: date, source: source, title: title}"),
            default=True,
        ),
        QueryPreset(
            name="full",
            description="All latest news fields.",
            query="items",
        ),
    ],
    "news.get-agenda": [
        QueryPreset(
            name="summary",
            description="Economic and earnings agenda items.",
            query="items",
            default=True,
        ),
    ],
    "quotecast.chart": [
        QueryPreset(
            name="series",
            description="Overview of returned chart series metadata.",
            query=(
                "series[*].{id: id, kind: kind, expires: expires, "
                "start: start, resolution: resolution}"
            ),
        ),
        QueryPreset(
            name="price",
            description="Flattened price series points.",
            query="series[?kind=='price'].points[]",
        ),
        QueryPreset(
            name="volume",
            description="Flattened volume series points.",
            query="series[?kind=='volume'].points[]",
        ),
        QueryPreset(
            name="ohlc",
            description="Flattened OHLC bars.",
            query="series[?kind=='ohlc'].bars[]",
        ),
        QueryPreset(
            name="info",
            description="Object metadata fields for the first info series.",
            query="series[?kind=='info'] | [0].data",
        ),
        QueryPreset(
            name="raw",
            description="Flattened raw timeseries rows.",
            query="series[?kind=='raw'].rows[]",
        ),
    ],
}


AutoPresetSelector = Callable[[dict[str, QueryPreset], Any], QueryPreset | None]


def _auto_select_account_update(
    by_name: dict[str, QueryPreset],
    data: Any,
) -> QueryPreset | None:
    if not isinstance(data, dict):
        return None
    populated = [
        section
        for section in _SNAPSHOT_SECTION_TO_PRESET
        if data.get(section) is not None
    ]
    if len(populated) == 1:
        return by_name.get(_SNAPSHOT_SECTION_TO_PRESET[populated[0]])
    if len(populated) > 1:
        choices = ", ".join(_SNAPSHOT_SECTION_TO_PRESET[s] for s in populated)
        raise OutputFormatError(
            "Multiple sections present in 'account.get-update' response. "
            f"Select one with --query-preset <name> (populated: {choices})."
        )
    return None


def _select_chart_preset(
    by_name: dict[str, QueryPreset],
    data: Any,
) -> QueryPreset | None:
    series = data.get("series") if isinstance(data, dict) else None
    if not isinstance(series, list):
        return None
    kinds = [str(s.get("kind", "")) for s in series if isinstance(s, dict)]
    if len(series) == 1 and kinds:
        return by_name.get(kinds[0])
    # Points of several price, volume, or ohlc series fit in one table.
    for kind in ("price", "volume", "ohlc"):
        if set(kinds) == {kind}:
            return by_name.get(kind)
    return by_name.get("series")


_AUTO_SELECTORS: dict[str, AutoPresetSelector] = {
    "account.get-update": _auto_select_account_update,
    "quotecast.chart": _select_chart_preset,
}


def _parse_preset_entry(
    cmd_pattern: str,
    preset_name: Any,
    spec: Any,
    path: Path,
) -> QueryPreset:
    if not isinstance(preset_name, str) or not isinstance(spec, dict):
        raise OutputFormatError(
            f"Invalid preset {preset_name!r} under {cmd_pattern!r} in {path}."
        )
    if "name" in spec and spec["name"] != preset_name:
        raise OutputFormatError(
            f"Preset {preset_name!r} under {cmd_pattern!r} in {path} "
            f"cannot override name with {spec['name']!r}."
        )
    try:
        return QueryPreset.model_validate({**spec, "name": preset_name})
    except ValidationError as exc:
        raise OutputFormatError(
            f"Invalid preset {preset_name!r} under {cmd_pattern!r} in {path}: {exc}"
        ) from exc


def _parse_command_presets(
    cmd_pattern: Any,
    mapping: Any,
    path: Path,
) -> tuple[str, list[QueryPreset]]:
    if not isinstance(cmd_pattern, str) or not isinstance(mapping, dict):
        raise OutputFormatError(
            f"Invalid preset group {cmd_pattern!r} in {path}; "
            "expected {command_pattern: {preset_name: {...}}}."
        )
    entries = [
        _parse_preset_entry(cmd_pattern, preset_name, spec, path)
        for preset_name, spec in mapping.items()
    ]
    return cmd_pattern, entries


def load_user_presets(path: Path) -> dict[str, list[QueryPreset]]:
    """Load optional user-defined query presets from ``query_presets.json``."""
    if not path.exists():
        return {}
    raw = load_json_dict(path, label="query presets", error=OutputFormatError)
    return dict(
        _parse_command_presets(cmd_pattern, mapping, path)
        for cmd_pattern, mapping in raw.items()
    )


def _collect_matching(
    source: dict[str, list[QueryPreset]],
    command_id: str,
) -> list[QueryPreset]:
    wildcards: list[QueryPreset] = []
    exact: list[QueryPreset] = []
    for pattern, items in source.items():
        if pattern == command_id:
            exact.extend(items)
        elif any(ch in pattern for ch in "*?[") and fnmatch.fnmatchcase(
            command_id, pattern
        ):
            wildcards.extend(items)
    return [*wildcards, *exact]


def list_presets_for_command(
    command_id: str,
    *,
    user_presets: dict[str, list[QueryPreset]] | None = None,
) -> list[QueryPreset]:
    """Return merged built-in and user presets for ``command_id``."""
    merged: dict[str, QueryPreset] = {}
    for preset in _collect_matching(BUILTIN_PRESETS, command_id):
        merged[preset.name] = preset

    if user_presets:
        user_matches = _collect_matching(user_presets, command_id)
        user_has_default = any(p.default for p in user_matches)
        if user_has_default:
            merged = {
                name: p.model_copy(update={"default": False})
                for name, p in merged.items()
            }
        for preset in user_matches:
            merged[preset.name] = preset

    return list(merged.values())


def _preset_named(
    name: str, by_name: dict[str, QueryPreset], command_id: str
) -> QueryPreset:
    if name in by_name:
        return by_name[name]
    if by_name:
        raise OutputFormatError(
            f"Unknown --query-preset '{name}' for '{command_id}'. "
            f"Available presets: {', '.join(by_name)}."
        )
    raise OutputFormatError(
        f"Unknown --query-preset '{name}'; "
        f"no query presets are registered for '{command_id}'."
    )


def resolve_preset(
    command_id: str,
    *,
    preset_name: str | None,
    data: Any,
    use_default: bool,
    user_presets: dict[str, list[QueryPreset]] | None = None,
) -> QueryPreset | None:
    """Resolve the active ``QueryPreset`` for a command invocation."""
    presets = list_presets_for_command(command_id, user_presets=user_presets)
    by_name = {p.name: p for p in presets}
    if preset_name is not None:
        return _preset_named(preset_name, by_name, command_id)
    if not use_default:
        return None
    defaults = [p for p in presets if p.default]
    if defaults:
        return defaults[-1]
    selector = _AUTO_SELECTORS.get(command_id)
    return selector(by_name, data) if selector is not None else None
