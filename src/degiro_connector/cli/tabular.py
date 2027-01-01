"""2D tabular dataset IR, JSON coercion, auto-unwrapping, and cell formatting."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from degiro_connector.cli.query import OutputFormatError

Alignment = Literal["left", "right", "center"]


@dataclass(frozen=True)
class ColumnSpec:
    """Metadata for a single column in a ``TableDataset``."""

    key: str
    align: Alignment | None = None

    @property
    def label(self) -> str:
        return self.key


@dataclass(frozen=True)
class TableDataset:
    """2D tabular intermediate representation shared by table and CSV renderers."""

    columns: tuple[ColumnSpec, ...]
    rows: tuple[tuple[Any, ...], ...]


def parse_columns_arg(raw: str | None) -> list[str] | None:
    """Parse a comma-separated ``--columns`` string into a list of column names."""
    if raw is None:
        return None
    cols = [part.strip() for part in raw.split(",") if part.strip()]
    if not cols:
        raise OutputFormatError("--columns cannot be empty.")
    return cols


def _is_scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _is_numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_dict_of_dicts(data: dict[str, Any]) -> bool:
    if not data or not all(isinstance(v, dict) for v in data.values()):
        return False
    if len(data) == 1:
        return True
    key_sets = [set(v.keys()) for v in data.values()]
    return bool(set.intersection(*key_sets))


def auto_unwrap(data: Any) -> Any:
    """Unwrap single-collection wrapper objects for generic tabular rendering."""
    if isinstance(data, list):
        return data
    if not isinstance(data, dict) or not data:
        return data

    # Pattern 1: single-key {"data": {...}} envelope
    # (e.g. ProductInfo, account.get-info, company.get-profile)
    if set(data.keys()) == {"data"} and isinstance(data["data"], dict):
        return data["data"]

    # Pattern 2: wrapper dict with one list field + scalar metadata
    # (e.g. ProductBatch, AccountOverview, TransactionsHistory, History, NewsBatch)
    list_keys = [k for k, v in data.items() if isinstance(v, list)]
    other_values = [v for k, v in data.items() if k not in list_keys]
    if len(list_keys) == 1 and all(_is_scalar(v) for v in other_values):
        return data[list_keys[0]]

    return data


def format_cell(value: Any) -> str:
    """Format a single JSON-native cell value for terminal table or CSV output."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return str(value)


def _infer_alignments(
    columns: list[ColumnSpec],
    rows: list[tuple[Any, ...]],
) -> tuple[ColumnSpec, ...]:
    inferred: list[ColumnSpec] = []
    for idx, col in enumerate(columns):
        if col.align is not None:
            inferred.append(col)
            continue
        non_none = [row[idx] for row in rows if row[idx] is not None]
        if non_none and all(_is_numeric(v) for v in non_none):
            inferred.append(ColumnSpec(key=col.key, align="right"))
        else:
            inferred.append(col)
    return tuple(inferred)


def _select_columns(
    columns: list[ColumnSpec],
    rows: list[tuple[Any, ...]],
    selected_columns: list[str],
) -> tuple[list[ColumnSpec], list[tuple[Any, ...]]]:
    if not columns:
        return [ColumnSpec(key=name) for name in selected_columns], []

    exact_map: dict[str, int] = {}
    lower_map: dict[str, int] = {}
    for idx, col in enumerate(columns):
        exact_map.setdefault(col.key, idx)
        lower_map.setdefault(col.key.lower(), idx)

    indices: list[int] = []
    missing: list[str] = []
    for name in selected_columns:
        match = exact_map.get(name)
        if match is None:
            match = lower_map.get(name.lower())
        if match is None:
            missing.append(name)
        else:
            indices.append(match)

    if missing:
        available = ", ".join(col.key for col in columns)
        bad = ", ".join(missing)
        raise OutputFormatError(
            f"Unknown column(s): {bad}. Available columns: {available}."
        )

    new_columns = [columns[i] for i in indices]
    new_rows = [tuple(row[i] for i in indices) for row in rows]
    return new_columns, new_rows


def select_dataset_columns(
    dataset: TableDataset,
    selected_columns: list[str],
) -> TableDataset:
    """Filter and reorder columns of an existing ``TableDataset``."""
    new_columns, new_rows = _select_columns(
        list(dataset.columns),
        list(dataset.rows),
        selected_columns,
    )
    return TableDataset(
        columns=_infer_alignments(new_columns, new_rows),
        rows=tuple(new_rows),
    )


def _coerce_list_of_dicts(
    items: list[dict[str, Any]],
) -> tuple[list[ColumnSpec], list[tuple[Any, ...]]]:
    keys: list[str] = []
    seen: set[str] = set()
    for item in items:
        for key in item:
            if key not in seen:
                seen.add(key)
                keys.append(key)
    columns = [ColumnSpec(key=k) for k in keys]
    rows = [tuple(item.get(k) for k in keys) for item in items]
    return columns, rows


def _coerce_dict_of_dicts(
    mapping: dict[str, dict[str, Any]],
) -> tuple[list[ColumnSpec], list[tuple[Any, ...]]]:
    include_key = not all(
        "id" in inner and str(inner["id"]) == str(outer_key)
        for outer_key, inner in mapping.items()
    )
    inner_keys: list[str] = []
    seen: set[str] = set()
    for inner in mapping.values():
        for k in inner:
            if k not in seen:
                seen.add(k)
                inner_keys.append(k)

    key_col: str | None = None
    if include_key:
        candidate = "key"
        if candidate in seen:
            candidate = "_key"
            suffix = 1
            while candidate in seen:
                candidate = f"_key_{suffix}"
                suffix += 1
        key_col = candidate

    keys = ([key_col] if key_col is not None else []) + inner_keys
    columns = [ColumnSpec(key=k) for k in keys]
    rows: list[tuple[Any, ...]] = []
    for outer_key, inner in mapping.items():
        row_values: list[Any] = []
        for k in keys:
            if key_col is not None and k == key_col:
                row_values.append(outer_key)
            else:
                row_values.append(inner.get(k))
        rows.append(tuple(row_values))
    return columns, rows


def to_table_dataset(
    data: Any,
    *,
    selected_columns: list[str] | None = None,
) -> TableDataset:
    """Normalize arbitrary JSON-native data into a 2D ``TableDataset``."""
    columns: list[ColumnSpec] = []
    rows: list[tuple[Any, ...]] = []

    if data is None or data == [] or data == {}:
        pass
    elif isinstance(data, list):
        if all(isinstance(item, dict) for item in data):
            columns, rows = _coerce_list_of_dicts(data)
        elif all(isinstance(item, list) for item in data):
            max_len = max((len(item) for item in data), default=0)
            columns = [ColumnSpec(key=f"col_{i}") for i in range(max_len)]
            rows = [
                tuple(item[i] if i < len(item) else None for i in range(max_len))
                for item in data
            ]
        else:
            columns = [ColumnSpec(key="value")]
            rows = [(item,) for item in data]
    elif isinstance(data, dict):
        if _is_dict_of_dicts(data):
            columns, rows = _coerce_dict_of_dicts(data)
        else:
            columns = [ColumnSpec(key="field"), ColumnSpec(key="value")]
            rows = [(key, value) for key, value in data.items()]
    else:
        columns = [ColumnSpec(key="value")]
        rows = [(data,)]

    if selected_columns is not None:
        columns, rows = _select_columns(columns, rows, selected_columns)

    return TableDataset(
        columns=_infer_alignments(columns, rows),
        rows=tuple(rows),
    )
