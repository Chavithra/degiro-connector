"""Output serialization, tabular/CSV formatting pipeline, and error formatting."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
import os
import sys
from pathlib import Path
import stat
from typing import Any

from pydantic import TypeAdapter, ValidationError

from degiro_connector.cli.base import BaseCliContext, OutputFormat
from degiro_connector.cli.files import write_atomic
from degiro_connector.cli.presets import load_user_presets, resolve_preset
from degiro_connector.cli.query import (
    OutputFormatError,
    compile_query,
    evaluate_query,
)
from degiro_connector.cli.renderers import (
    parse_csv_report,
    render_csv,
    render_json,
    render_table,
)
from degiro_connector.cli.tabular import (
    ColumnSpec,
    TableDataset,
    auto_unwrap,
    dataset_to_records,
    select_dataset_columns,
    strip_terminal_controls,
    to_table_dataset,
)
from degiro_connector.core.exceptions import (
    DeGiroAuthError,
    OperationNotAllowedError,
)
from degiro_connector.trading.models.account import Format, Report
from degiro_connector.trading.models.company_logo import CompanyLogo

_ANY_ADAPTER: TypeAdapter[Any] = TypeAdapter(Any)


class ResultOutputError(Exception):
    """Raised when a state-changing command succeeded but its output failed."""

    def __init__(self, command_id: str, result: Any, cause: Exception) -> None:
        super().__init__(f"'{command_id}' succeeded, but its output failed: {cause}")
        self.result = result
        self.cause = cause


class UnknownOutcomeError(Exception):
    """Raised when a state-changing command may have been applied despite failing."""

    def __init__(self, command_id: str, cause: Exception) -> None:
        super().__init__(
            f"'{command_id}' may have taken effect. "
            "Check your DEGIRO account before repeating the command."
        )
        self.cause = cause


def _link_target(out: Path) -> Path:
    return Path(os.path.realpath(out))


def _default_new_file_mode() -> int | None:
    # The umask can only be read by setting it, for the whole process: not
    # thread-safe, which is fine for a CLI that writes files from one thread.
    if os.name != "posix":
        return None
    umask = os.umask(0o077)
    os.umask(umask)
    return 0o666 & ~umask


def _write_bytes_output(data: bytes, out: Path) -> None:
    target = _link_target(out)
    if target.exists() and not target.is_file():
        target.write_bytes(data)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = (
        stat.S_IMODE(target.stat().st_mode)
        if target.exists()
        else _default_new_file_mode()
    )
    write_atomic(target, data, mode=mode)


def _write_text_output(text: str, out: Path | None) -> None:
    if out is not None:
        _write_bytes_output(text.encode("utf-8"), out)
        return
    sys.stdout.write(text)


def _validate_existing_target(out: Path, target: Path) -> None:
    if target.is_dir():
        raise OutputFormatError(f"--out path is a directory: {out}")
    if not os.access(target, os.W_OK):
        raise OutputFormatError(f"--out path is not writable: {out}")
    if target.is_file() and not os.access(target.parent, os.W_OK | os.X_OK):
        raise OutputFormatError(f"--out parent directory is not writable: {out}")


def _validate_out_path(out: Path) -> None:
    """Reject an ``--out`` path that cannot be written, before any request is sent."""
    target = _link_target(out)
    if target.exists():
        _validate_existing_target(out, target)
        return
    existing = next(parent for parent in target.parents if parent.exists())
    if not existing.is_dir() or not os.access(existing, os.W_OK | os.X_OK):
        raise OutputFormatError(f"--out path is not writable: {out}")


def validate_output_options(ctx: BaseCliContext, *, command_id: str) -> None:
    """Validate ``--out``, ``--query``, and ``--query-preset`` eagerly."""
    if ctx.out is not None:
        _validate_out_path(ctx.out)
    if ctx.query is not None:
        compile_query(ctx.query)
    if ctx.query_preset is not None:
        user_presets = load_user_presets(ctx.query_presets_file)
        resolve_preset(
            command_id,
            preset_name=ctx.query_preset,
            data=None,
            use_default=False,
            user_presets=user_presets,
        )


def _write_raw_text_output(text: str, out: Path | None) -> None:
    if out is not None:
        _write_text_output(text, out)
        return
    sys.stdout.write(text)
    if text and not text.endswith("\n"):
        sys.stdout.write("\n")


def _with_unique_labels(dataset: TableDataset) -> TableDataset:
    """Name blank and repeated columns, which would overwrite each other in JSON."""
    labels = [col.label for col in dataset.columns]
    unique: list[str] = []
    for idx, label in enumerate(labels):
        if not label.strip() or label in unique:
            label = f"{label.strip() or 'col'}_{idx}"
            while label in labels or label in unique:
                label += "_"
        unique.append(label)
    return TableDataset(
        columns=tuple(ColumnSpec(key=label) for label in unique),
        rows=dataset.rows,
    )


def _render_dataset(dataset: TableDataset, ctx: BaseCliContext) -> str:
    if ctx.output == "table":
        return render_table(dataset, styled=ctx.styled_tables, no_header=ctx.no_header)
    return render_csv(dataset, delimiter=ctx.csv_delimiter, no_header=ctx.no_header)


def _reject_report_transform(result: Report, ctx: BaseCliContext) -> None:
    if ctx.output_override is not None or ctx.columns is not None:
        raise OutputFormatError(
            f"Cannot render {result.format.value!r} report as {ctx.output}; "
            "re-run with --format csv."
        )


def _emit_binary_report(result: Report, content: bytes, ctx: BaseCliContext) -> None:
    _reject_report_transform(result, ctx)
    if ctx.out is None:
        # DEGIRO answers ``xls`` requests with XLSX, which is a ZIP file.
        suffix = "xlsx" if content[:2] == b"PK" else result.format.value
        raise ValueError(
            f"Binary {result.format.value.upper()} report ({len(content)} bytes). "
            f"Re-run with --out report.{suffix}."
        )
    _write_bytes_output(content, ctx.out)


def _emit_csv_report(content: str, ctx: BaseCliContext) -> None:
    if (
        ctx.output == "csv"
        and ctx.columns is None
        and not ctx.no_header
        and ctx.csv_delimiter == ","
    ):
        _write_raw_text_output(content, ctx.out)
        return
    dataset = parse_csv_report(content)
    if ctx.output == "json" or ctx.columns is not None:
        dataset = _with_unique_labels(dataset)
    if ctx.columns is not None:
        dataset = select_dataset_columns(dataset, ctx.columns)
    text = (
        render_json(dataset_to_records(dataset), pretty_json=ctx.pretty_json)
        if ctx.output == "json"
        else _render_dataset(dataset, ctx)
    )
    _write_text_output(text, ctx.out)


def _emit_report(result: Report, ctx: BaseCliContext) -> None:
    if ctx.query is not None or ctx.query_preset is not None:
        raise OutputFormatError(
            "Raw DEGIRO Report output does not support --query or --query-preset."
        )
    if isinstance(result.content, bytes):
        _emit_binary_report(result, result.content, ctx)
    elif result.format is Format.CSV:
        _emit_csv_report(result.content, ctx)
    else:
        _reject_report_transform(result, ctx)
        _write_raw_text_output(result.content, ctx.out)


def _emit_company_logo(result: CompanyLogo, ctx: BaseCliContext) -> None:
    options = (ctx.output_override, ctx.query, ctx.query_preset, ctx.columns)
    if any(option is not None for option in options):
        raise OutputFormatError(
            f"Binary CompanyLogo ({result.content_type}) cannot be formatted "
            f"with --output {ctx.output}, --query, --query-preset, or --columns."
        )
    if ctx.out is None:
        raise ValueError(
            f"Binary CompanyLogo ({result.content_type}, "
            f"{len(result.content)} bytes). "
            f"Re-run with --out logo{result.extension}."
        )
    _write_bytes_output(result.content, ctx.out)


def _project(
    result: Any, ctx: BaseCliContext, command_id: str
) -> tuple[Any, Sequence[str] | None]:
    """Apply the query or preset; return the data and the columns to keep."""
    canonical = _ANY_ADAPTER.dump_python(result, mode="json")
    if ctx.query is not None:
        return evaluate_query(ctx.query, canonical), ctx.columns
    preset = resolve_preset(
        command_id,
        preset_name=ctx.query_preset,
        data=canonical,
        use_default=ctx.output != "json",
        user_presets=load_user_presets(ctx.query_presets_file),
    )
    if preset is not None:
        return evaluate_query(preset.query, canonical), ctx.columns or preset.columns
    if ctx.output != "json":
        canonical = auto_unwrap(canonical)
    return canonical, ctx.columns


def _emit_data(result: Any, ctx: BaseCliContext, command_id: str) -> None:
    transforms = (ctx.query, ctx.query_preset, ctx.columns)
    if ctx.output == "json" and all(option is None for option in transforms):
        indent = 2 if ctx.pretty_json else None
        payload = _ANY_ADAPTER.dump_json(result, indent=indent) + b"\n"
        _write_text_output(payload.decode("utf-8"), ctx.out)
        return
    projected, columns = _project(result, ctx, command_id)
    if ctx.output != "json":
        dataset = to_table_dataset(projected, selected_columns=columns)
        _write_text_output(_render_dataset(dataset, ctx), ctx.out)
        return
    if columns is not None:
        projected = dataset_to_records(
            to_table_dataset(auto_unwrap(projected), selected_columns=columns)
        )
    _write_text_output(render_json(projected, pretty_json=ctx.pretty_json), ctx.out)


def emit_result(
    result: Any,
    *,
    ctx: BaseCliContext,
    command_id: str,
    default_format: OutputFormat | None = None,
) -> None:
    """Write a result as asked; ``default_format`` applies without ``--output``."""
    if default_format is not None and ctx.output_override is None:
        ctx = replace(ctx, output=default_format)
    if isinstance(result, CompanyLogo):
        _emit_company_logo(result, ctx)
    elif isinstance(result, Report):
        _emit_report(result, ctx)
    else:
        _emit_data(result, ctx, command_id)


def emit_schema(
    build: Callable[[], Any], *, ctx: BaseCliContext, command_id: str, is_index: bool
) -> None:
    """Write a command index in the chosen format, or one JSON Schema as JSON."""
    validate_output_options(ctx, command_id=command_id)
    emit_result(
        build(),
        ctx=ctx,
        command_id=command_id,
        default_format=None if is_index else "json",
    )


def _write_error(text: str) -> None:
    sys.stderr.write(strip_terminal_controls(text))


def emit_error(exc: Exception) -> int:
    """Write a concise error message to stderr and return an exit code."""
    if isinstance(exc, ResultOutputError):
        try:
            result = _ANY_ADAPTER.dump_json(exc.result).decode("utf-8")
        except Exception:
            result = repr(exc.result)
        _write_error(f"Error: {exc}\nDo not repeat the command. Result: {result}\n")
        return 5
    if isinstance(exc, UnknownOutcomeError):
        code = emit_error(exc.cause)
        _write_error(f"Warning: {exc}\n")
        return code
    if isinstance(exc, OperationNotAllowedError):
        _write_error(f"Error: {exc} (Blocked by active --allowlist guard.)\n")
        return 4
    if isinstance(exc, DeGiroAuthError):
        _write_error(f"Auth error: {exc}\n")
        return 3
    if isinstance(exc, (ValidationError, ValueError)):
        _write_error(f"Validation error: {exc}\n")
        return 2
    _write_error(f"Error: {exc}\n")
    return 1
