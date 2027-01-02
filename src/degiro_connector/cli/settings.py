"""Save and show the ``config.json`` settings shared by both namespaces."""

from __future__ import annotations

from collections.abc import Collection, Mapping
import json
from pathlib import Path
import sys
from typing import Any

from pydantic import BaseModel

from degiro_connector.cli.base import (
    VALID_OUTPUT_FORMATS,
    BaseCliContext,
    SharedCliConfig,
    config_error,
    parse_output_format,
    validate_timeout,
)
from degiro_connector.cli.files import delete_file, prompt_stderr, write_config_file
from degiro_connector.cli.renderers import normalize_csv_delimiter


def prompt_bool(label: str, current: bool) -> bool:
    hint = "y" if current else "n"
    raw = prompt_stderr(f"{label} (y/n) [{hint}]: ").strip().lower()
    if raw == "":
        return current
    if raw in ("y", "yes", "true", "1"):
        return True
    if raw in ("n", "no", "false", "0"):
        return False
    raise ValueError(f"Invalid yes/no value for {label}: {raw!r}")


def _prompt_timeout(current: float) -> float:
    raw = prompt_stderr(f"timeout (seconds) [{current}]: ").strip()
    if raw == "":
        return current
    try:
        return validate_timeout(float(raw))
    except ValueError as exc:
        raise ValueError(f"Invalid number for timeout (seconds): {raw!r}") from exc


def prompt_shared_settings(current: SharedCliConfig) -> dict[str, Any]:
    """Ask for each shared setting; Enter keeps the current one."""
    formats = ", ".join(VALID_OUTPUT_FORMATS)
    raw_output = prompt_stderr(f"output ({formats}) [{current.output}]: ").strip()
    output = parse_output_format(raw_output) if raw_output else current.output
    delimiter = current.csv_delimiter
    if output == "csv":
        hint = "tab" if delimiter == "\t" else delimiter
        raw_delimiter = prompt_stderr(f"csv delimiter [{hint}]: ").strip()
        delimiter = (
            normalize_csv_delimiter(raw_delimiter) if raw_delimiter else delimiter
        )
    return {
        "output": output,
        "csv_delimiter": delimiter,
        "timeout": _prompt_timeout(current.timeout),
        "pretty_json": prompt_bool("pretty JSON", current.pretty_json),
        "rich_help": prompt_bool("rich --help", current.rich_help),
    }


def shared_updates(
    *,
    timeout: float | None,
    pretty_json: bool | None,
    rich_help: bool | None,
    output: str | None,
    csv_delimiter: str | None,
) -> dict[str, Any]:
    """Validate the shared settings given as ``config-setup`` flags."""
    updates: dict[str, Any] = {
        "timeout": validate_timeout(timeout) if timeout is not None else None,
        "pretty_json": pretty_json,
        "rich_help": rich_help,
        "output": parse_output_format(output) if output is not None else None,
        "csv_delimiter": (
            normalize_csv_delimiter(csv_delimiter)
            if csv_delimiter is not None
            else None
        ),
    }
    return {name: value for name, value in updates.items() if value is not None}


def require_readable_config(ctx: BaseCliContext) -> None:
    """Refuse to replace settings that could not be read, such as the allowlist."""
    if ctx.config_load_error is not None:
        raise ValueError(
            f"{ctx.config_load_error} Fix or delete the file, or replace it by "
            "running 'degiro-connector trading config-setup' without flags."
        )


def save_settings(
    ctx: BaseCliContext,
    model: type[BaseModel],
    updates: Mapping[str, Any],
    *,
    removed: Collection[str] = (),
) -> dict[str, object]:
    """Write *updates* to ``config.json`` (0644), keeping what it already says."""
    kept = {k: v for k, v in ctx.file_config.items() if k not in removed}
    settings = {**model().model_dump(), **kept, **updates}
    write_config_file(
        ctx.config_file, json.dumps(settings, indent=2) + "\n", mode=0o644
    )
    return {"path": str(ctx.config_file), "action": "updated"}


def note_config_error(ctx: BaseCliContext, *, fixed: Collection[str] = ()) -> None:
    """Say on stderr what is still wrong with ``config.json`` after a setup."""
    error = config_error(ctx, fixed=fixed)
    if error is not None:
        sys.stderr.write(f"Note: {error}\n")


def file_status(path: Path) -> dict[str, object]:
    return {"path": str(path), "exists": path.exists()}


def file_kept(path: Path) -> dict[str, object]:
    return {"path": str(path), "action": "kept" if path.exists() else "absent"}


def file_removal(path: Path, removed: bool) -> dict[str, object]:
    return {"path": str(path), "action": "deleted" if removed else "absent"}


def clear_settings(ctx: BaseCliContext, *, delete: bool) -> dict[str, object]:
    """Delete ``config.json`` if asked to, else report that it is kept."""
    if not delete:
        return file_kept(ctx.config_file)
    removed = delete_file(ctx.config_file)
    if removed:
        sys.stderr.write(
            "Note: the settings of trading and quotecast are back to their defaults; "
            "the default allowlist, 'all', allows trades.\n"
        )
    return file_removal(ctx.config_file, removed)


def shared_status(ctx: BaseCliContext, **own_settings: object) -> dict[str, Any]:
    """Describe each setting with its source, and the files shared by namespaces."""
    values = {
        "timeout": ctx.request_timeout,
        "pretty_json": ctx.pretty_json,
        "rich_help": ctx.rich_help,
        "output": ctx.output,
        "csv_delimiter": ctx.csv_delimiter,
        **own_settings,
    }
    return {
        "settings": {
            name: {"value": value, "source": ctx.setting_sources.get(name, "default")}
            for name, value in values.items()
        },
        "config_file": file_status(ctx.config_file),
        "query_presets_file": file_status(ctx.query_presets_file),
    }
