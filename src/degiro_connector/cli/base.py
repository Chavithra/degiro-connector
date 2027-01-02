"""Shared namespace-agnostic CLI configuration, paths, and formatting context."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import sys
from typing import Any, Literal, TypeVar

import cyclopts
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from degiro_connector.cli.files import load_json_dict
from degiro_connector.cli.query import OutputFormatError, compile_query
from degiro_connector.cli.renderers import normalize_csv_delimiter
from degiro_connector.cli.tabular import parse_columns_arg

OutputFormat = Literal["json", "table", "csv"]
SettingSource = Literal["cli", "env", "file", "default"]
_NumberT = TypeVar("_NumberT", int, float)
_SettingT = TypeVar("_SettingT")
_ConfigT = TypeVar("_ConfigT", bound=BaseModel)

APP_DIR_NAME = "degiro-connector"
CONFIG_FILENAME = "config.json"
QUERY_PRESETS_FILENAME = "query_presets.json"
TRADING_ONLY_SETTINGS = frozenset({"allowlist", "auto_login"})
"""Settings of ``config.json`` that only the ``trading`` namespace reads."""
REPAIR_COMMANDS = frozenset({"config-setup", "config-clear"})
"""Commands that run despite an invalid ``config.json``, to let users fix it."""
VALID_OUTPUT_FORMATS: tuple[OutputFormat, ...] = ("json", "table", "csv")

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"0", "false", "no", "off"})


def parse_output_format(raw: str) -> OutputFormat:
    """Validate and normalize an ``--output`` format string."""
    normalized = raw.strip().lower()
    if normalized == "json":
        return "json"
    if normalized == "table":
        return "table"
    if normalized == "csv":
        return "csv"
    valid = ", ".join(VALID_OUTPUT_FORMATS)
    raise OutputFormatError(f"Invalid output format: {raw!r}. Valid choices: {valid}.")


def validate_timeout(value: float) -> float:
    """Validate that an HTTP timeout is a finite positive number."""
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"Timeout must be a finite positive number, got {value!r}.")
    return float(value)


def env_bool(name: str) -> bool | None:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return None
    low = raw.strip().lower()
    if low in _TRUTHY:
        return True
    if low in _FALSY:
        return False
    raise ValueError(f"Invalid boolean for {name}: {raw!r}")


def _env_number(
    name: str, parse: Callable[[str], _NumberT], kind: str
) -> _NumberT | None:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return None
    try:
        return parse(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid {kind} for {name}: {raw!r}") from exc


def env_int(name: str) -> int | None:
    return _env_number(name, int, "integer")


def env_float(name: str) -> float | None:
    return _env_number(name, float, "float")


def env_path(name: str) -> Path | None:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return None
    return Path(raw).expanduser()


def resolve_path(flag: Path | None, env_name: str, default: Path) -> Path:
    if flag is not None:
        return flag.expanduser()
    env_val = env_path(env_name)
    return env_val if env_val is not None else default


def default_config_dir() -> Path:
    """Return the XDG config directory for ``degiro-connector``."""
    env_dir = os.environ.get("DEGIRO_CONFIG_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / APP_DIR_NAME


class SharedCliConfig(BaseModel):
    """Non-secret formatting defaults shared across CLI namespaces."""

    model_config = ConfigDict(extra="ignore")

    timeout: float = 30.0
    pretty_json: bool = True
    rich_help: bool = True
    output: OutputFormat = "table"
    csv_delimiter: str = ","

    @field_validator("timeout")
    @classmethod
    def _validate_timeout(cls, value: float) -> float:
        return validate_timeout(value)

    @field_validator("output", mode="before")
    @classmethod
    def _validate_output(cls, value: Any) -> OutputFormat:
        if isinstance(value, str):
            return parse_output_format(value)
        raise OutputFormatError(f"Invalid output format: {value!r}.")

    @field_validator("csv_delimiter")
    @classmethod
    def _validate_csv_delimiter(cls, value: str) -> str:
        return normalize_csv_delimiter(value)


def check_settings(
    model: type[BaseModel], settings: Mapping[str, Any]
) -> dict[str, str]:
    """Return what is wrong with each invalid setting."""
    try:
        model.model_validate(settings)
    except ValidationError as exc:
        return {
            str(error["loc"][0]): error["msg"].removeprefix("Value error, ")
            for error in exc.errors()
        }
    return {}


def valid_settings(
    model: type[_ConfigT], settings: Mapping[str, Any], problems: Mapping[str, str]
) -> _ConfigT:
    """Return *settings* with the default of each one that has a problem."""
    return model.model_validate(
        {name: value for name, value in settings.items() if name not in problems}
    )


class SettingResolver:
    """Resolve settings (flag > ``DEGIRO_*`` > file > default), noting each source."""

    def __init__(self, file_cfg: BaseModel) -> None:
        self._in_file = file_cfg.model_fields_set
        self.sources: dict[str, SettingSource] = {}

    def __call__(
        self,
        name: str,
        flag: _SettingT | None,
        read_env: Callable[[str], _SettingT | None],
        saved: _SettingT,
    ) -> _SettingT:
        if flag is not None:
            self.sources[name] = "cli"
            return flag
        env_value = read_env(f"DEGIRO_{name.upper()}")
        if env_value is not None:
            self.sources[name] = "env"
            return env_value
        self.sources[name] = "file" if name in self._in_file else "default"
        return saved


@dataclass(frozen=True, kw_only=True)
class BaseCliContext:
    """Runtime configuration resolved by root ``app.meta``; namespaces extend it."""

    config_dir: Path
    config_file: Path
    query_presets_file: Path
    file_config: Mapping[str, Any] = field(default_factory=dict)
    """``config.json`` as it was when the command started."""
    config_load_error: str | None = None
    """Why ``config.json`` could not be read at all."""
    config_problems: Mapping[str, str] = field(default_factory=dict)
    """What is wrong with each setting of ``config.json`` that cannot be used."""
    unknown_settings: tuple[str, ...] = ()
    """Names in ``config.json`` that no namespace knows, such as typos."""
    setting_sources: Mapping[str, SettingSource] = field(default_factory=dict)
    out: Path | None = None
    output: OutputFormat = "table"
    output_override: OutputFormat | None = None
    query: str | None = None
    query_preset: str | None = None
    columns: tuple[str, ...] | None = None
    csv_delimiter: str = ","
    no_header: bool = False
    pretty_json: bool = True
    rich_help: bool = True
    json_payload: str | None = None
    request_timeout: float = 30.0

    @property
    def styled_tables(self) -> bool:
        """Return True when tables go to a terminal that may show colours."""
        return self.out is None and sys.stdout.isatty() and self.rich_help


def make_default_base_context() -> BaseCliContext:
    """Build a default shared context rooted at ``default_config_dir()``."""
    cfg_dir = default_config_dir()
    return BaseCliContext(
        config_dir=cfg_dir,
        config_file=cfg_dir / CONFIG_FILENAME,
        query_presets_file=cfg_dir / QUERY_PRESETS_FILENAME,
    )


_BASE_CONTEXT_VAR: ContextVar[BaseCliContext | None] = ContextVar(
    "degiro_base_cli_context",
    default=None,
)


def get_base_context() -> BaseCliContext:
    ctx = _BASE_CONTEXT_VAR.get()
    return ctx if ctx is not None else make_default_base_context()


def set_base_context(ctx: BaseCliContext) -> Token[BaseCliContext | None]:
    return _BASE_CONTEXT_VAR.set(ctx)


def reset_base_context(token: Token[BaseCliContext | None]) -> None:
    _BASE_CONTEXT_VAR.reset(token)


def new_app(name: str, help: str) -> cyclopts.App:
    """Create an app whose errors and return values are left to ``run_cli()``."""
    app = cyclopts.App(name=name, help=help)
    for part in (app, app.meta):
        part.exit_on_error = False
        part.print_error = False
        part.result_action = "return_value"
        part.help_formatter = "default" if sys.stdout.isatty() else "plain"
    return app


def drop_separator(tokens: tuple[str, ...]) -> tuple[str, ...]:
    """Remove the ``--`` that ends the options of a meta app."""
    return tokens[1:] if tokens[:1] == ("--",) else tokens


@contextmanager
def with_help_formatter(app: Any, *, rich_help: bool) -> Iterator[None]:
    """Temporarily force plain help formatting when non-TTY or ``--no-rich-help``."""
    prev_app_formatter = app.help_formatter
    prev_meta_formatter = app.meta.help_formatter
    try:
        if not rich_help or not sys.stdout.isatty():
            app.help_formatter = "plain"
            app.meta.help_formatter = "plain"
        yield
    finally:
        app.help_formatter = prev_app_formatter
        app.meta.help_formatter = prev_meta_formatter


def config_error(ctx: BaseCliContext, *, fixed: Collection[str] = ()) -> str | None:
    """Say why ``config.json`` is invalid, leaving out the *fixed* settings."""
    if ctx.config_load_error is not None:
        return ctx.config_load_error
    problems = [
        f"{name!r}: {problem.rstrip('.')}"
        for name, problem in ctx.config_problems.items()
        if name not in fixed
    ]
    if not problems:
        return None
    return f"Invalid config file {ctx.config_file}: {'; '.join(problems)}."


def _require_valid_config(ctx: BaseCliContext, namespace: str) -> None:
    error = config_error(ctx)
    if error is None:
        return
    if ctx.config_load_error is not None:
        namespace = "trading"  # Quotecast does not replace the whole file.
    raise ValueError(
        f"{error} Edit the file or run 'degiro-connector {namespace} config-setup'."
    )


def run_tokens(
    app: cyclopts.App,
    tokens: tuple[str, ...],
    ctx: BaseCliContext,
    dispatch_json: Callable[[tuple[str, ...], str], None],
) -> None:
    """Run a namespace command from its flags, or from the ``--json`` payload."""
    tokens = drop_separator(tokens)
    if not REPAIR_COMMANDS.intersection(tokens[:1]):
        _require_valid_config(ctx, app.name[0])
    with with_help_formatter(app, rich_help=ctx.rich_help):
        if ctx.json_payload is None:
            app(tokens)
        elif not tokens:
            raise ValueError("--json requires a target command.")
        else:
            dispatch_json(tokens, ctx.json_payload)


def env_str(name: str) -> str | None:
    return os.environ.get(name) or None


def _env_output(name: str) -> OutputFormat | None:
    raw = env_str(name)
    return parse_output_format(raw) if raw is not None else None


def _read_config(path: Path) -> tuple[dict[str, Any], str | None]:
    """Return the content of ``config.json``, or why it cannot be read."""
    if not path.exists():
        return {}, None
    try:
        return load_json_dict(path, label="config"), None
    except ValueError as exc:
        return {}, f"{str(exc).rstrip('.')}."


def build_base_context(
    *,
    config_dir: Path | None = None,
    config_file: Path | None = None,
    query_presets_file: Path | None = None,
    out: Path | None = None,
    output: str | None = None,
    query: str | None = None,
    query_preset: str | None = None,
    columns: str | None = None,
    csv_delimiter: str | None = None,
    no_header: bool = False,
    pretty_json: bool | None = None,
    rich_help: bool | None = None,
    json_payload: str | None = None,
    timeout: float | None = None,
) -> BaseCliContext:
    """Merge root CLI flags > ``DEGIRO_*`` env vars > ``config.json`` > defaults."""
    resolved_dir = (
        config_dir.expanduser() if config_dir is not None else default_config_dir()
    )
    resolved_config = resolve_path(
        config_file, "DEGIRO_CONFIG_FILE", resolved_dir / CONFIG_FILENAME
    )
    resolved_presets = resolve_path(
        query_presets_file,
        "DEGIRO_QUERY_PRESETS_FILE",
        resolved_dir / QUERY_PRESETS_FILENAME,
    )
    file_config, load_error = _read_config(resolved_config)
    problems = check_settings(SharedCliConfig, file_config)
    file_cfg = valid_settings(SharedCliConfig, file_config, problems)
    known = TRADING_ONLY_SETTINGS.union(SharedCliConfig.model_fields)
    resolve = SettingResolver(file_cfg)
    explicit_output = parse_output_format(output) if output is not None else None
    resolved_output = resolve("output", explicit_output, _env_output, file_cfg.output)
    resolved_delimiter = normalize_csv_delimiter(
        resolve("csv_delimiter", csv_delimiter, env_str, file_cfg.csv_delimiter)
    )
    resolved_pretty_json = resolve(
        "pretty_json", pretty_json, env_bool, file_cfg.pretty_json
    )
    resolved_rich_help = resolve("rich_help", rich_help, env_bool, file_cfg.rich_help)
    resolved_timeout = resolve("timeout", timeout, env_float, file_cfg.timeout)

    if query is not None and query_preset is not None:
        raise OutputFormatError(
            "Cannot combine --query and --query-preset; use one or the other."
        )
    if query is not None:
        compile_query(query)

    return BaseCliContext(
        config_dir=resolved_dir,
        config_file=resolved_config,
        query_presets_file=resolved_presets,
        file_config=file_config,
        config_load_error=load_error,
        config_problems=problems,
        unknown_settings=tuple(name for name in file_config if name not in known),
        setting_sources=resolve.sources,
        out=out.expanduser() if out is not None else None,
        output=resolved_output,
        output_override=explicit_output,
        query=query,
        query_preset=query_preset,
        columns=parse_columns_arg(columns),
        csv_delimiter=resolved_delimiter,
        no_header=no_header,
        pretty_json=resolved_pretty_json,
        rich_help=resolved_rich_help,
        json_payload=json_payload,
        request_timeout=validate_timeout(resolved_timeout),
    )
