"""Output serialization, tabular/CSV formatting pipeline, and error formatting."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter, ValidationError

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
    TableDataset,
    auto_unwrap,
    parse_columns_arg,
    select_dataset_columns,
    to_table_dataset,
)
from degiro_connector.core.exceptions import (
    DeGiroAuthError,
    OperationNotAllowedError,
)
from degiro_connector.trading.models.account import Format, Report
from degiro_connector.trading.models.company_logo import CompanyLogo

if TYPE_CHECKING:
    from degiro_connector.cli.runtime import CliContext, OutputFormat

_ANY_ADAPTER: TypeAdapter[Any] = TypeAdapter(Any)


def _write_bytes_output(data: bytes, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{out.name}.",
        suffix=".tmp",
        dir=out.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except Exception:
            os.close(fd)
            raise
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, out)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _write_text_output(text: str, out: Path | None) -> None:
    if out is not None:
        _write_bytes_output(text.encode("utf-8"), out)
        return
    sys.stdout.write(text)


def validate_output_options(ctx: CliContext, *, command_id: str | None) -> None:
    """Validate ``--query``, ``--query-preset``, and ``query_presets.json`` eagerly."""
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


def _dataset_to_records(dataset: TableDataset) -> list[dict[str, Any]]:
    return [
        {col.label: row[idx] for idx, col in enumerate(dataset.columns)}
        for row in dataset.rows
    ]


def _project_data(
    canonical: Any,
    *,
    command_id: str | None,
    output_format: OutputFormat,
    query: str | None,
    query_preset: str | None,
    presets_file: Path | None,
) -> tuple[Any, list[str] | None]:
    if query is not None:
        return evaluate_query(query, canonical), None

    user_presets = load_user_presets(presets_file) if presets_file is not None else None
    preset = resolve_preset(
        command_id,
        preset_name=query_preset,
        data=canonical,
        use_default=(output_format != "json"),
        user_presets=user_presets,
    )
    if preset is not None:
        return evaluate_query(preset.query, canonical), preset.columns
    if output_format != "json":
        return auto_unwrap(canonical), None
    return canonical, None


def _emit_report(
    result: Report,
    *,
    out: Path | None,
    output_format: OutputFormat,
    output_override: OutputFormat | None,
    query: str | None,
    query_preset: str | None,
    columns: list[str] | None,
    csv_delimiter: str,
    no_header: bool,
    pretty_json: bool,
    rich_help: bool,
) -> None:
    if query is not None or query_preset is not None:
        raise OutputFormatError(
            "Raw DEGIRO Report output does not support --query or --query-preset."
        )

    if result.is_binary:
        if output_override is not None or columns is not None:
            fmt_label = output_override or output_format
            raise OutputFormatError(
                f"Cannot render {result.format.value!r} report as {fmt_label}; "
                "re-run with --format csv."
            )
        raw_bytes = (
            result.content
            if isinstance(result.content, bytes)
            else result.content.encode("utf-8")
        )
        if out is None:
            raise ValueError(
                f"Binary {result.format.value.upper()} report "
                f"({len(raw_bytes)} bytes). "
                f"Re-run with --out report.{result.format.value}."
            )
        _write_bytes_output(raw_bytes, out)
        return

    if not isinstance(result.content, str):
        raise TypeError(
            f"Expected text report content, got {type(result.content).__name__}."
        )

    if result.format != Format.CSV:
        if output_override is not None or columns is not None:
            fmt_label = output_override or output_format
            raise OutputFormatError(
                f"Cannot render {result.format.value!r} report as {fmt_label}; "
                "re-run with --format csv."
            )
        _write_raw_text_output(result.content, out)
        return

    if output_format == "json" and columns is None:
        _write_raw_text_output(result.content, out)
        return

    if (
        output_format == "csv"
        and columns is None
        and not no_header
        and csv_delimiter == ","
    ):
        _write_raw_text_output(result.content, out)
        return

    dataset = parse_csv_report(result.content)
    if columns is not None:
        dataset = select_dataset_columns(dataset, columns)

    if output_format == "table":
        styled = out is None and sys.stdout.isatty() and rich_help
        _write_text_output(
            render_table(dataset, styled=styled, no_header=no_header),
            out,
        )
        return

    if output_format == "csv":
        _write_text_output(
            render_csv(dataset, delimiter=csv_delimiter, no_header=no_header),
            out,
        )
        return

    # output_format == "json" with explicit --columns on a CSV report
    _write_text_output(
        render_json(_dataset_to_records(dataset), pretty_json=pretty_json),
        out,
    )


def emit_result(
    result: Any,
    *,
    out: Path | None = None,
    pretty_json: bool = True,
    ctx: CliContext | None = None,
    command_id: str | None = None,
    default_format: OutputFormat | None = None,
) -> None:
    """Write a service result to ``out`` or stdout using the configured output format."""
    eff_out = ctx.out if ctx is not None else out
    eff_pretty = ctx.pretty_json if ctx is not None else pretty_json
    output_override = ctx.output_override if ctx is not None else None
    if default_format is not None and output_override is None:
        eff_output: OutputFormat = default_format
    else:
        eff_output = ctx.output if ctx is not None else "table"
    eff_query = ctx.query if ctx is not None else None
    eff_preset = ctx.query_preset if ctx is not None else None
    eff_columns = (
        list(ctx.parsed_columns)
        if ctx is not None and ctx.parsed_columns is not None
        else (parse_columns_arg(ctx.columns) if ctx is not None else None)
    )
    eff_delimiter = ctx.csv_delimiter if ctx is not None else ","
    eff_no_header = ctx.no_header if ctx is not None else False
    eff_rich_help = ctx.rich_help if ctx is not None else True
    eff_presets_file = ctx.query_presets_file if ctx is not None else None

    if isinstance(result, CompanyLogo):
        if (
            output_override is not None
            or eff_query is not None
            or eff_preset is not None
            or eff_columns is not None
        ):
            fmt_label = output_override or eff_output
            raise OutputFormatError(
                f"Binary CompanyLogo ({result.content_type}) cannot be formatted "
                f"with --output {fmt_label}, --query, --query-preset, or --columns."
            )
        if eff_out is None:
            raise ValueError(
                f"Binary CompanyLogo ({result.content_type}, "
                f"{len(result.content)} bytes). "
                f"Re-run with --out logo{result.extension}."
            )
        _write_bytes_output(result.content, eff_out)
        return

    if isinstance(result, Report):
        _emit_report(
            result,
            out=eff_out,
            output_format=eff_output,
            output_override=output_override,
            query=eff_query,
            query_preset=eff_preset,
            columns=eff_columns,
            csv_delimiter=eff_delimiter,
            no_header=eff_no_header,
            pretty_json=eff_pretty,
            rich_help=eff_rich_help,
        )
        return

    # Fast path for default JSON output with no query/preset/columns transforms.
    if (
        eff_output == "json"
        and eff_query is None
        and eff_preset is None
        and eff_columns is None
    ):
        payload = _ANY_ADAPTER.dump_json(result, indent=2 if eff_pretty else None)
        if eff_out is not None:
            _write_bytes_output(payload + b"\n", eff_out)
            return
        sys.stdout.write(payload.decode("utf-8") + "\n")
        return

    # Stage 1: Canonicalize to JSON-native Python primitives.
    canonical = _ANY_ADAPTER.dump_python(result, mode="json")

    # Stage 2: Filter / project (--query > --query-preset > default > auto-unwrap).
    projected, preset_columns = _project_data(
        canonical,
        command_id=command_id,
        output_format=eff_output,
        query=eff_query,
        query_preset=eff_preset,
        presets_file=eff_presets_file,
    )
    selected_columns = eff_columns if eff_columns is not None else preset_columns

    # Stage 3 & 4: Render JSON, Rich table, or CSV.
    if eff_output == "json":
        if selected_columns is not None:
            dataset = to_table_dataset(
                auto_unwrap(projected),
                selected_columns=selected_columns,
            )
            projected = _dataset_to_records(dataset)
        _write_text_output(render_json(projected, pretty_json=eff_pretty), eff_out)
        return

    dataset = to_table_dataset(projected, selected_columns=selected_columns)
    if eff_output == "table":
        styled = eff_out is None and sys.stdout.isatty() and eff_rich_help
        _write_text_output(
            render_table(dataset, styled=styled, no_header=eff_no_header),
            out=eff_out,
        )
        return

    _write_text_output(
        render_csv(dataset, delimiter=eff_delimiter, no_header=eff_no_header),
        eff_out,
    )


def emit_error(exc: Exception) -> int:
    """Write a concise error message to stderr and return an exit code."""
    if isinstance(exc, OperationNotAllowedError):
        sys.stderr.write(f"Error: {exc} (Blocked by active --allowlist guard.)\n")
        return 4
    if isinstance(exc, DeGiroAuthError):
        sys.stderr.write(f"Auth error: {exc}\n")
        return 3
    if isinstance(exc, (ValidationError, ValueError)):
        sys.stderr.write(f"Validation error: {exc}\n")
        return 2
    sys.stderr.write(f"Error: {exc}\n")
    return 1
