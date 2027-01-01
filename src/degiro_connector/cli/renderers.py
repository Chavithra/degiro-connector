"""JSON, Rich terminal table, and RFC 4180 CSV renderers for the CLI."""

from __future__ import annotations

import csv
import io
import json
import shutil
from typing import Any

from rich import box
from rich.console import Console
from rich.table import Table

from degiro_connector.cli.query import OutputFormatError
from degiro_connector.cli.tabular import ColumnSpec, TableDataset, format_cell


def normalize_csv_delimiter(raw: str) -> str:
    """Validate and normalize a CSV delimiter option (supports ``tab``/``\\t``)."""
    if raw.lower() in ("tab", "\\t"):
        return "\t"
    if len(raw) != 1 or raw in ('"', "\n", "\r"):
        raise OutputFormatError(
            "CSV delimiter must be a single character "
            f"(excluding quote/newline, or 'tab'), got {raw!r}."
        )
    return raw


def render_json(data: Any, *, pretty_json: bool) -> str:
    """Render JSON-native Python data to a newline-terminated JSON string."""
    return (
        json.dumps(
            data,
            indent=2 if pretty_json else None,
            ensure_ascii=False,
        )
        + "\n"
    )


def render_table(
    dataset: TableDataset,
    *,
    styled: bool,
    no_header: bool = False,
    width: int | None = None,
) -> str:
    """Render a ``TableDataset`` to a terminal-ready or plain ASCII table."""
    if not dataset.columns and not dataset.rows:
        return "" if no_header else "(no rows)\n"

    table = Table(
        box=box.SIMPLE_HEAVY if styled else box.ASCII,
        show_header=not no_header,
        header_style="bold" if styled else "",
    )
    for col in dataset.columns:
        table.add_column(
            col.label,
            justify=col.align or "left",
            overflow="fold",
        )
    for row in dataset.rows:
        table.add_row(*(format_cell(cell) for cell in row))

    resolved_width = (
        width
        if width is not None
        else (shutil.get_terminal_size((120, 24)).columns if styled else 120)
    )
    buffer = io.StringIO()
    console = Console(
        file=buffer,
        force_terminal=styled,
        no_color=not styled,
        color_system="auto" if styled else None,
        width=resolved_width,
        highlight=False,
    )
    console.print(table)
    return buffer.getvalue()


def render_csv(
    dataset: TableDataset,
    *,
    delimiter: str = ",",
    no_header: bool = False,
) -> str:
    """Render a ``TableDataset`` to a UTF-8 CSV string."""
    sep = normalize_csv_delimiter(delimiter)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=sep, lineterminator="\n")
    if dataset.columns and not no_header:
        writer.writerow([col.label for col in dataset.columns])
    for row in dataset.rows:
        writer.writerow([format_cell(cell) for cell in row])
    return buffer.getvalue()


def parse_csv_report(content: str) -> TableDataset:
    """Parse a raw DEGIRO CSV report string into a ``TableDataset``."""
    reader = csv.reader(io.StringIO(content.lstrip("\ufeff")))
    all_rows = [row for row in reader if any(cell != "" for cell in row)]
    if not all_rows:
        return TableDataset(columns=(), rows=())

    header = all_rows[0]
    width = max(len(row) for row in all_rows)
    header_cols = [header[i] if i < len(header) else f"col_{i}" for i in range(width)]
    columns = tuple(ColumnSpec(key=col) for col in header_cols)
    body: list[tuple[Any, ...]] = []
    for raw_row in all_rows[1:]:
        padded = [raw_row[i] if i < len(raw_row) else "" for i in range(width)]
        body.append(tuple(padded))
    return TableDataset(columns=columns, rows=tuple(body))
