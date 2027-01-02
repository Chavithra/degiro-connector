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
from rich.text import Text

from degiro_connector.cli.query import OutputFormatError
from degiro_connector.cli.tabular import (
    ColumnSpec,
    TableDataset,
    format_cell,
    strip_terminal_controls,
)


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


def _literal(value: Any) -> Text:
    """Show *value* as it is: no Rich markup, emoji codes, or terminal escapes."""
    return Text(strip_terminal_controls(format_cell(value)))


def build_rich_table(
    dataset: TableDataset, *, styled: bool, no_header: bool = False
) -> Table:
    """Build the Rich table shared by one-shot and live rendering."""
    table = Table(
        box=box.SIMPLE_HEAVY if styled else box.ASCII,
        show_header=not no_header,
        header_style="bold" if styled else "",
    )
    for col in dataset.columns:
        table.add_column(
            _literal(col.label), justify=col.align or "left", overflow="fold"
        )
    for row in dataset.rows:
        table.add_row(*(_literal(cell) for cell in row))
    return table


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
        markup=False,
        highlight=False,
    )
    console.print(build_rich_table(dataset, styled=styled, no_header=no_header))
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
    rows = [row for row in reader if any(row)]
    if not rows:
        return TableDataset(columns=(), rows=())
    width = max(map(len, rows))
    header, *body = rows
    names = [*header, *(f"col_{i}" for i in range(len(header), width))]
    return TableDataset(
        columns=tuple(ColumnSpec(key=name) for name in names),
        rows=tuple((*row, *[""] * (width - len(row))) for row in body),
    )
