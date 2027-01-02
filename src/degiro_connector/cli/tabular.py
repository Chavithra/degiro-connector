"""2D tabular dataset IR, JSON coercion, auto-unwrapping, and cell formatting."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from degiro_connector.cli.query import OutputFormatError

Alignment = Literal["left", "right", "center"]

_TERMINAL_CONTROLS = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"  # CSI: colours, cursor moves, clearing
    # OSC, DCS, SOS, PM, APC (titles, links, clipboard), only if terminated.
    r"|(?:\x1b[\]PX^_]|[\x90\x98\x9d-\x9f])[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"
    r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]"  # any other control except tab and newline
)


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


def dataset_to_records(dataset: TableDataset) -> list[dict[str, Any]]:
    labels = [col.label for col in dataset.columns]
    return [dict(zip(labels, row)) for row in dataset.rows]


def parse_columns_arg(raw: str | None) -> tuple[str, ...] | None:
    """Parse a comma-separated ``--columns`` string into column names."""
    if raw is None:
        return None
    cols = tuple(part.strip() for part in raw.split(",") if part.strip())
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


def _is_single_list_wrapper(data: dict[str, Any]) -> str | None:
    list_keys = [k for k, v in data.items() if isinstance(v, list)]
    if len(list_keys) != 1:
        return None
    if all(_is_scalar(v) for k, v in data.items() if k != list_keys[0]):
        return list_keys[0]
    return None


def auto_unwrap(data: Any) -> Any:
    """Unwrap single-collection wrapper objects for generic tabular rendering."""
    if not isinstance(data, dict) or not data:
        return data

    # Pattern 1: single-key {"data": {...}} envelope
    if set(data.keys()) == {"data"} and isinstance(data["data"], dict):
        return data["data"]

    # Pattern 2: wrapper dict with one list field + scalar metadata
    list_key = _is_single_list_wrapper(data)
    return data[list_key] if list_key is not None else data


def format_cell(value: Any) -> str:
    """Format a single JSON-native cell value for terminal table or CSV output."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return str(value)


def strip_terminal_controls(text: str) -> str:
    """Remove what a terminal would execute instead of showing."""
    return _TERMINAL_CONTROLS.sub("", text)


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


def infer_alignments(
    columns: Sequence[ColumnSpec],
    rows: Sequence[tuple[Any, ...]],
) -> tuple[ColumnSpec, ...]:
    """Infer right alignment for numeric columns."""
    return _infer_alignments(list(columns), list(rows))


def match_columns(names: Sequence[str], selected_columns: Sequence[str]) -> list[int]:
    """Return the index in *names* of each selected column, ignoring case."""
    exact_map: dict[str, int] = {}
    lower_map: dict[str, int] = {}
    for idx, key in enumerate(names):
        exact_map.setdefault(key, idx)
        lower_map.setdefault(key.lower(), idx)

    indices: list[int] = []
    missing: list[str] = []
    for name in selected_columns:
        match = exact_map.get(name, lower_map.get(name.lower()))
        if match is None:
            missing.append(name)
        else:
            indices.append(match)
    if missing:
        available = ", ".join(names)
        bad = ", ".join(missing)
        raise OutputFormatError(
            f"Unknown column(s): {bad}. Available columns: {available}."
        )
    return indices


def _select_columns(
    columns: list[ColumnSpec],
    rows: list[tuple[Any, ...]],
    selected_columns: Sequence[str],
) -> tuple[list[ColumnSpec], list[tuple[Any, ...]]]:
    if not columns:
        return [ColumnSpec(key=name) for name in selected_columns], []
    indices = match_columns([col.key for col in columns], selected_columns)
    new_columns = [columns[i] for i in indices]
    new_rows = [tuple(row[i] for i in indices) for row in rows]
    return new_columns, new_rows


def select_dataset_columns(
    dataset: TableDataset,
    selected_columns: Sequence[str],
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


def _pick_key_column(seen: set[str]) -> str:
    if "key" not in seen:
        return "key"
    candidate = "_key"
    suffix = 1
    while candidate in seen:
        candidate = f"_key_{suffix}"
        suffix += 1
    return candidate


def _build_dict_row(
    outer_key: str,
    inner: dict[str, Any],
    keys: list[str],
    key_col: str | None,
) -> tuple[Any, ...]:
    return tuple(outer_key if k == key_col else inner.get(k) for k in keys)


def _coerce_dict_of_dicts(
    mapping: dict[str, dict[str, Any]],
) -> tuple[list[ColumnSpec], list[tuple[Any, ...]]]:
    include_key = not all(
        "id" in inner and str(inner["id"]) == str(outer_key)
        for outer_key, inner in mapping.items()
    )
    inner_keys = list(dict.fromkeys(k for inner in mapping.values() for k in inner))
    key_col = _pick_key_column(set(inner_keys)) if include_key else None
    keys = ([key_col] if key_col is not None else []) + inner_keys
    columns = [ColumnSpec(key=k) for k in keys]
    rows = [
        _build_dict_row(outer_key, inner, keys, key_col)
        for outer_key, inner in mapping.items()
    ]
    return columns, rows


def _coerce_list_of_lists(
    items: list[list[Any]],
) -> tuple[list[ColumnSpec], list[tuple[Any, ...]]]:
    width = max(map(len, items), default=0)
    columns = [ColumnSpec(key=f"col_{i}") for i in range(width)]
    return columns, [(*item, *[None] * (width - len(item))) for item in items]


def _coerce_list(
    data: list[Any],
) -> tuple[list[ColumnSpec], list[tuple[Any, ...]]]:
    if all(isinstance(item, dict) for item in data):
        return _coerce_list_of_dicts(data)
    if all(isinstance(item, list) for item in data):
        return _coerce_list_of_lists(data)
    return [ColumnSpec(key="value")], [(item,) for item in data]


def _coerce_dict(
    data: dict[str, Any],
) -> tuple[list[ColumnSpec], list[tuple[Any, ...]]]:
    if _is_dict_of_dicts(data):
        return _coerce_dict_of_dicts(data)
    return [ColumnSpec(key="field"), ColumnSpec(key="value")], [
        (key, value) for key, value in data.items()
    ]


def to_table_dataset(
    data: Any,
    *,
    selected_columns: Sequence[str] | None = None,
) -> TableDataset:
    """Normalize arbitrary JSON-native data into a 2D ``TableDataset``."""
    if data is None or data == [] or data == {}:
        columns: list[ColumnSpec] = []
        rows: list[tuple[Any, ...]] = []
    elif isinstance(data, list):
        columns, rows = _coerce_list(data)
    elif isinstance(data, dict):
        columns, rows = _coerce_dict(data)
    else:
        columns, rows = [ColumnSpec(key="value")], [(data,)]

    if selected_columns is not None:
        columns, rows = _select_columns(columns, rows, selected_columns)

    return TableDataset(
        columns=_infer_alignments(columns, rows),
        rows=tuple(rows),
    )
