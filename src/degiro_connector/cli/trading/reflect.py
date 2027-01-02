"""Generic runtime reflection from TradingClient services to Cyclopts apps."""

from __future__ import annotations

import copy
import functools
import inspect
import operator
import re
import types
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import (
    Annotated,
    Any,
    Literal,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

import cyclopts
import requests
from cyclopts import Parameter, Token
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    TypeAdapter,
    create_model,
)

from degiro_connector.cli.base import validate_timeout
from degiro_connector.cli.json_input import load_json_source, safe_json_schema
from degiro_connector.cli.output import (
    ResultOutputError,
    UnknownOutcomeError,
    emit_result,
    validate_output_options,
)
from degiro_connector.cli.presets import list_presets_for_command, load_user_presets
from degiro_connector.cli.trading.runtime import (
    CliContext,
    get_context,
    open_trading_client,
    resolve_allowed_operations,
)
from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    OperationNotAllowedError,
)
from degiro_connector.trading.operations import (
    Operation,
    TRADE_OPERATIONS,
    WORKSPACE_WRITE_OPERATIONS,
)
from degiro_connector.trading.services import (
    AccountService,
    CompanyService,
    FavoritesService,
    NewsService,
    NotesService,
    OrdersService,
    PortfolioService,
    ProductsService,
    SecuritiesLendingService,
    get_company_logo,
    get_company_logo_url,
)

_STATE_CHANGING_COMMANDS: frozenset[str] = frozenset(
    op.value for op in TRADE_OPERATIONS | WORKSPACE_WRITE_OPERATIONS
)

SERVICE_REGISTRY: dict[str, tuple[str, type[Any]]] = {
    "account": ("account", AccountService),
    "portfolio": ("portfolio", PortfolioService),
    "orders": ("orders", OrdersService),
    "products": ("products", ProductsService),
    "company": ("company", CompanyService),
    "news": ("news", NewsService),
    "favorites": ("favorites", FavoritesService),
    "notes": ("notes", NotesService),
    "securities-lending": ("securities_lending", SecuritiesLendingService),
}

PUBLIC_HELPERS: dict[str, list[Callable[..., Any]]] = {
    "company": [get_company_logo, get_company_logo_url],
}


@dataclass(frozen=True)
class CommandSpec:
    """Metadata for one auto-discovered CLI command."""

    path: tuple[str, ...]
    client_attr: str | None
    method_name: str
    callable_obj: Callable[..., Any]
    params: list[inspect.Parameter]
    param_types: dict[str, Any]
    return_type: Any
    doc: str | None


def _kebab(name: str) -> str:
    s = name.replace("_", "-")
    if s.isupper() or (s.endswith("s") and len(s) > 1 and s[:-1].isupper()):
        return s.lower()
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1-\2", s)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", s)
    return s.lower()


def _variant_name(model_cls: type[BaseModel]) -> str:
    name = model_cls.__name__
    if name.startswith("Checked") and len(name) > len("Checked"):
        name = name.removeprefix("Checked")
    for suffix in ("Request", "Order"):
        if name.endswith(suffix) and len(name) > len(suffix):
            name = name[: -len(suffix)]
            break
    return _kebab(name)


def _is_union_origin(origin: Any) -> bool:
    return origin in (Union, types.UnionType)


def _unwrap_optional(annotation: Any) -> tuple[Any, bool]:
    origin = get_origin(annotation)
    if _is_union_origin(origin):
        args = get_args(annotation)
        non_none = [a for a in args if a is not type(None)]
        if len(non_none) == 1 and len(non_none) < len(args):
            return non_none[0], True
    return annotation, False


def _is_http_session_type(annotation: Any) -> bool:
    base, _ = _unwrap_optional(annotation)
    return base is requests.Session


def _is_model_type(annotation: Any) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, BaseModel)


def _model_union_members(annotation: Any) -> list[type[BaseModel]] | None:
    origin = get_origin(annotation)
    if _is_union_origin(origin):
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) >= 2 and all(_is_model_type(a) for a in args):
            return list(args)
    return None


def _is_list_of_models(annotation: Any) -> bool:
    base, _ = _unwrap_optional(annotation)
    if get_origin(base) is list:
        args = get_args(base)
        return len(args) == 1 and _is_model_type(args[0])
    return False


def _enum_class_for_annotation(annotation: Any) -> type[Enum] | None:
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return annotation
    if get_origin(annotation) is Literal:
        args = get_args(annotation)
        if args and all(isinstance(a, Enum) for a in args):
            enum_cls: type[Enum] = type(args[0])
            if all(type(a) is enum_cls for a in args):
                return enum_cls
    return None


def _match_enum_str(enum_cls: type[Enum], value: str) -> Any:
    for member in enum_cls:
        if str(member.value) == value:
            return member
    norm = value.upper().replace("-", "_")
    return enum_cls.__members__.get(norm, value)


def _normalize_enum_value(enum_cls: type[Enum], value: Any) -> Any:
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        return _match_enum_str(enum_cls, value)
    if isinstance(value, int) and not isinstance(value, bool):
        for member in enum_cls:
            if member.value == value:
                return member
    return value


def _make_enum_normalizer(enum_cls: type[Enum]) -> Callable[[Any], Any]:
    def _normalize(value: Any) -> Any:
        return _normalize_enum_value(enum_cls, value)

    return _normalize


def _wrap_enum_annotation(base_ann: Any, is_opt: bool) -> Any:
    enum_cls = _enum_class_for_annotation(base_ann)
    if enum_cls is None:
        return None
    validator = BeforeValidator(_make_enum_normalizer(enum_cls))
    wrapped: Any = operator.getitem(Annotated, (base_ann, validator))
    return (wrapped | None) if is_opt else wrapped


@functools.lru_cache(maxsize=None)
def _make_cli_model(model_cls: type[BaseModel]) -> type[BaseModel]:
    """Create a CLI-friendly shadow model accepting Enum names and values."""
    fields: dict[str, Any] = {}
    for field_name, field_info in model_cls.model_fields.items():
        ann = field_info.annotation
        if ann is None:
            continue
        base_ann, is_opt = _unwrap_optional(ann)
        if (
            get_origin(base_ann) is Literal
            and len(get_args(base_ann)) == 1
            and not field_info.is_required()
        ):
            # Skip fixed discriminator flags (e.g., LimitOrder.order_type).
            continue
        wrapped_enum = _wrap_enum_annotation(base_ann, is_opt)
        new_ann: Any = wrapped_enum if wrapped_enum is not None else ann
        cli_field = copy.copy(field_info)
        cli_field.alias = None
        cli_field.validation_alias = None
        cli_field.serialization_alias = None
        fields[field_name] = (new_ann, cli_field)

    cli_cls = create_model(
        f"{model_cls.__name__}Cli",
        __config__=ConfigDict(extra="forbid", validate_by_name=True),
        **fields,
    )
    cli_cls.__doc__ = model_cls.__doc__
    return cli_cls


def _all_fields_optional(model_cls: type[BaseModel]) -> bool:
    return all(not f.is_required() for f in model_cls.model_fields.values())


def _unwrap_model_arg(value: Any, real_cls: type[BaseModel]) -> Any:
    if value is None:
        return None
    if isinstance(value, real_cls):
        return value
    if isinstance(value, BaseModel):
        data = {
            name: getattr(value, name)
            for name in value.model_fields_set
            if name in real_cls.model_fields
        }
        return real_cls.model_validate(data)
    return real_cls.model_validate(value)


def _json_list_converter(type_: Any, tokens: list[Token]) -> Any:
    if len(tokens) == 1:
        parsed = load_json_source(tokens[0].value)
    else:
        parsed = [load_json_source(t.value) for t in tokens]
    return _validate_json(parsed, type_)


def _is_list_of_scalars(annotation: Any) -> bool:
    base, _ = _unwrap_optional(annotation)
    if get_origin(base) is list:
        args = get_args(base)
        return len(args) == 1 and not _is_model_type(args[0])
    return False


def _rewrite_param_for_cli(
    p: inspect.Parameter,
    ann: Any,
    *,
    model_param_count: int,
    real_models: dict[str, tuple[type[BaseModel], bool]],
) -> inspect.Parameter:
    base_ann, is_opt = _unwrap_optional(ann)
    default = p.default
    if _is_model_type(base_ann) and model_param_count == 1:
        cli_model = _make_cli_model(base_ann)
        real_models[p.name] = (base_ann, is_opt)
        if is_opt or _all_fields_optional(cli_model):
            ann = Annotated[cli_model | None, Parameter(name="*")]
            if default is inspect.Parameter.empty:
                default = None
        else:
            ann = Annotated[cli_model, Parameter(name="*")]
    elif _is_list_of_models(ann):
        ann = Annotated[
            ann,
            Parameter(converter=_json_list_converter, json_list=False),
        ]
    elif _is_list_of_scalars(ann):
        ann = Annotated[ann, Parameter(consume_multiple=True)]
    elif (wrapped_enum := _wrap_enum_annotation(base_ann, is_opt)) is not None:
        ann = wrapped_enum
    return inspect.Parameter(name=p.name, kind=p.kind, default=default, annotation=ann)


def _resolve_request_timeout(explicit: Mapping[str, Any], ctx: CliContext) -> float:
    """Validate an explicit ``request_timeout``, or use the global ``--timeout``."""
    value = explicit.get("request_timeout")
    return ctx.request_timeout if value is None else validate_timeout(value)


def _unwrap_model_args(
    call_kwargs: dict[str, Any],
    real_models: dict[str, tuple[type[BaseModel], bool]],
) -> None:
    """Turn the models built from CLI flags back into the library's own."""
    for name, (real_cls, is_optional) in real_models.items():
        value = call_kwargs.get(name)
        if value is None and not is_optional:
            value = {}
        call_kwargs[name] = _unwrap_model_arg(value, real_cls)


def _make_proxy(spec: CommandSpec) -> Callable[..., Any]:
    real_models: dict[str, tuple[type[BaseModel], bool]] = {}
    annotations = {p.name: spec.param_types.get(p.name, Any) for p in spec.params}
    model_param_count = sum(
        _is_model_type(_unwrap_optional(ann)[0]) for ann in annotations.values()
    )
    new_params = [
        _rewrite_param_for_cli(
            p,
            annotations[p.name],
            model_param_count=model_param_count,
            real_models=real_models,
        )
        for p in spec.params
    ]
    sig = inspect.Signature(new_params)

    def _runner(*args: Any, **kwargs: Any) -> Any:
        ctx = get_context()
        bound = sig.bind(*args, **kwargs)
        explicit = dict(bound.arguments)
        bound.apply_defaults()
        call_kwargs = dict(bound.arguments)
        _unwrap_model_args(call_kwargs, real_models)
        if "request_timeout" in sig.parameters:
            call_kwargs["request_timeout"] = _resolve_request_timeout(explicit, ctx)
        _invoke_spec(spec, call_kwargs, ctx)

    _runner.__signature__ = sig  # type: ignore[attr-defined]
    _runner.__annotations__ = {p.name: p.annotation for p in new_params} | {
        "return": Any
    }
    _runner.__doc__ = spec.doc
    _runner.__name__ = spec.method_name
    return _runner


def _changes_state(spec: CommandSpec) -> bool:
    return f"{spec.client_attr}.{spec.method_name}" in _STATE_CHANGING_COMMANDS


def _is_outcome_unknown(exc: Exception) -> bool:
    """Return True when DEGIRO may have applied the request despite *exc*."""
    if isinstance(exc, DeGiroHTTPError):
        return exc.status_code >= 500
    return isinstance(exc, (DeGiroTransportError, DeGiroValidationError))


def _invoke_spec(
    spec: CommandSpec,
    call_kwargs: dict[str, Any],
    ctx: CliContext,
) -> Any:
    command_id = ".".join(spec.path)
    validate_output_options(ctx, command_id=command_id)
    result = _execute_spec(spec, call_kwargs, ctx)
    try:
        emit_result(result, ctx=ctx, command_id=command_id)
    except Exception as exc:
        if not _changes_state(spec):
            raise
        raise ResultOutputError(command_id, result, exc) from exc
    return result


def _execute_spec(
    spec: CommandSpec,
    call_kwargs: dict[str, Any],
    ctx: CliContext,
) -> Any:
    if spec.client_attr is None:
        return spec.callable_obj(**call_kwargs)

    op_name = f"{spec.client_attr}.{spec.method_name}"
    try:
        op = Operation(op_name)
    except ValueError as exc:
        raise RuntimeError(
            f"Service method '{op_name}' is not mapped to an Operation."
        ) from exc
    allowed = resolve_allowed_operations(ctx)
    if allowed is not None and op not in allowed:
        raise OperationNotAllowedError(op, url=op.value)

    with open_trading_client(ctx) as client:
        service = getattr(client, spec.client_attr)
        try:
            return getattr(service, spec.method_name)(**call_kwargs)
        except Exception as exc:
            if not (_changes_state(spec) and _is_outcome_unknown(exc)):
                raise
            raise UnknownOutcomeError(".".join(spec.path), exc) from exc


def _first_doc_line(doc: str | None) -> str:
    if not doc:
        return ""
    for line in doc.strip().splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _resolve_callable_info(
    func: Callable[..., Any],
) -> tuple[list[inspect.Parameter], dict[str, Any], Any]:
    sig = inspect.signature(func)
    hints = get_type_hints(func)
    params: list[inspect.Parameter] = []
    for name, p in sig.parameters.items():
        if name == "self":
            continue
        ann = hints.get(name, p.annotation)
        if _is_http_session_type(ann):
            continue
        params.append(p)
    return_type = hints.get("return", Any)
    return params, hints, return_type


def _register_callable(
    target_app: cyclopts.App,
    catalog: dict[tuple[str, ...], CommandSpec],
    *,
    group_path: tuple[str, ...],
    cmd_name: str,
    client_attr: str | None,
    method_name: str,
    func: Callable[..., Any],
) -> None:
    params, hints, return_type = _resolve_callable_info(func)
    spec = CommandSpec(
        path=(*group_path, cmd_name),
        client_attr=client_attr,
        method_name=method_name,
        callable_obj=func,
        params=params,
        param_types={p.name: hints.get(p.name, Any) for p in params},
        return_type=return_type,
        doc=func.__doc__,
    )

    def _add(app: cyclopts.App, added: CommandSpec) -> None:
        catalog[added.path] = added
        app.command(_make_proxy(added), name=added.path[-1])

    for name, annotation in spec.param_types.items():
        members = _model_union_members(annotation)
        if members:
            break
    else:
        _add(target_app, spec)
        return

    # One subcommand per model that the parameter accepts.
    sub_app = cyclopts.App(
        name=cmd_name, help=_first_doc_line(func.__doc__) or " ".join(spec.path)
    )
    for model_cls in members:
        variant = replace(
            spec,
            path=(*spec.path, _variant_name(model_cls)),
            param_types={**spec.param_types, name: model_cls},
            doc=model_cls.__doc__ or func.__doc__,
        )
        _add(sub_app, variant)
    target_app.command(sub_app)


def build_service_apps(
    *,
    service_registry: dict[str, tuple[str, type[Any]]] | None = None,
    public_helpers: dict[str, list[Callable[..., Any]]] | None = None,
) -> tuple[list[cyclopts.App], dict[tuple[str, ...], CommandSpec]]:
    """Build Cyclopts sub-apps for all TradingClient services and public helpers."""
    registry = SERVICE_REGISTRY if service_registry is None else service_registry
    helpers = PUBLIC_HELPERS if public_helpers is None else public_helpers
    apps: list[cyclopts.App] = []
    catalog: dict[tuple[str, ...], CommandSpec] = {}

    for group_name, (client_attr, service_cls) in registry.items():
        svc_app = cyclopts.App(
            name=group_name,
            help=_first_doc_line(service_cls.__doc__)
            or f"{service_cls.__name__} commands.",
        )
        for method_name, method in inspect.getmembers(
            service_cls, predicate=inspect.isfunction
        ):
            if method_name.startswith("_"):
                continue
            _register_callable(
                svc_app,
                catalog,
                group_path=(group_name,),
                cmd_name=method_name.replace("_", "-"),
                client_attr=client_attr,
                method_name=method_name,
                func=method,
            )

        for helper in helpers.get(group_name, []):
            _register_callable(
                svc_app,
                catalog,
                group_path=(group_name,),
                cmd_name=helper.__name__.replace("_", "-"),
                client_attr=None,
                method_name=helper.__name__,
                func=helper,
            )

        apps.append(svc_app)

    return apps, catalog


def resolve_command_spec(
    catalog: dict[tuple[str, ...], CommandSpec],
    tokens: tuple[str, ...],
) -> CommandSpec | None:
    """Match CLI tokens exactly against the discovered command catalog."""
    return catalog.get(tokens)


def _normalize_json(value: Any, annotation: Any) -> Any:
    """Replace Enum names by members, so that JSON accepts what flags accept."""
    base, _ = _unwrap_optional(annotation)
    if _is_model_type(base) and isinstance(value, dict):
        return _normalize_model_json(value, base)
    if get_origin(base) is list and isinstance(value, list):
        item_type = get_args(base)[0]
        return [_normalize_json(item, item_type) for item in value]
    enum_cls = _enum_class_for_annotation(base)
    return value if enum_cls is None else _normalize_enum_value(enum_cls, value)


def _normalize_model_json(
    value: dict[str, Any], model_cls: type[BaseModel]
) -> dict[str, Any]:
    annotations = {
        key: info.annotation
        for name, info in model_cls.model_fields.items()
        for key in (name, info.alias, info.validation_alias)
        if isinstance(key, str)
    }
    return {
        key: _normalize_json(item, annotations.get(key)) for key, item in value.items()
    }


def _validate_json(value: Any, annotation: Any) -> Any:
    """Validate *value* with the real type, so that all its validators run."""
    if isinstance(value, bool) and not (
        {Any, bool} & {annotation, *get_args(annotation)}
    ):
        # Pydantic would turn it into 0 or 1, a valid id.
        raise ValueError("Expected a value other than a boolean.")
    return TypeAdapter(annotation).validate_python(_normalize_json(value, annotation))


def _extract_single_json_kwarg(
    only: inspect.Parameter,
    p_type: Any,
    payload: Any,
) -> dict[str, Any]:
    if (
        isinstance(payload, dict)
        and payload == {}
        and (only.default is not inspect.Parameter.empty)
    ):
        return {}
    raw_val = (
        payload[only.name]
        if isinstance(payload, dict) and set(payload.keys()) == {only.name}
        else payload
    )
    return {only.name: _validate_json(raw_val, p_type)}


def _validate_json_object_keys(spec: CommandSpec, payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError(
            f"Command '{' '.join(spec.path)}' expects a JSON object "
            f"with keys: {[p.name for p in spec.params]}."
        )
    allowed_keys = {p.name for p in spec.params}
    unknown = sorted(set(payload.keys()) - allowed_keys)
    if unknown:
        raise ValueError(
            f"Unknown JSON parameter(s) {unknown} for "
            f"'{' '.join(spec.path)}'. Expected keys: {sorted(allowed_keys)}."
        )
    return payload


def _extract_json_call_kwargs(
    spec: CommandSpec,
    payload: Any,
) -> dict[str, Any]:
    if len(spec.params) == 1:
        only = spec.params[0]
        return _extract_single_json_kwarg(only, spec.param_types[only.name], payload)
    if len(spec.params) == 0:
        if payload not in (None, {}):
            raise ValueError(f"Command '{' '.join(spec.path)}' accepts no parameters.")
        return {}
    obj = _validate_json_object_keys(spec, payload)
    call_kwargs: dict[str, Any] = {}
    for p in spec.params:
        if p.name in obj:
            call_kwargs[p.name] = _validate_json(obj[p.name], spec.param_types[p.name])
        elif p.default is inspect.Parameter.empty:
            raise ValueError(
                f"Missing required JSON parameter '{p.name}' "
                f"for '{' '.join(spec.path)}'."
            )
    return call_kwargs


def invoke_command_with_json(
    spec: CommandSpec,
    raw_json: str,
    ctx: CliContext,
) -> Any:
    """Validate a JSON payload against ``spec`` and invoke the target callable."""
    payload = load_json_source(raw_json)
    call_kwargs = _extract_json_call_kwargs(spec, payload)
    if "request_timeout" in spec.param_types:
        call_kwargs["request_timeout"] = _resolve_request_timeout(call_kwargs, ctx)
    return _invoke_spec(spec, call_kwargs, ctx)


def build_schema_output(
    catalog: dict[tuple[str, ...], CommandSpec],
    target: str | None = None,
    *,
    query_presets_file: Path | None = None,
    cli_prefix: str = "degiro-connector trading",
) -> dict[str, Any] | list[dict[str, Any]]:
    """Return a command index or Pydantic JSON Schema for one command."""
    if target is None:
        return [
            {
                "command": ".".join(path),
                "cli": f"{cli_prefix} {' '.join(path)}",
                "summary": _first_doc_line(spec.doc),
                "requires_auth": spec.client_attr is not None,
            }
            for path, spec in sorted(catalog.items())
        ]

    parts = tuple(p for p in re.split(r"[.\s]+", target.strip()) if p)
    spec = catalog.get(parts)
    if spec is None:
        raise ValueError(
            f"Unknown command '{target}'. "
            f"Run '{cli_prefix} schema' to list available commands."
        )

    parameters: dict[str, Any] = {}
    for p in spec.params:
        schema = safe_json_schema(spec.param_types[p.name])
        schema["required"] = p.default is inspect.Parameter.empty
        parameters[p.name] = schema

    command_id = ".".join(spec.path)
    user_presets = (
        load_user_presets(query_presets_file)
        if query_presets_file is not None
        else None
    )
    query_presets = [
        {
            "name": preset.name,
            "default": preset.default,
            "description": preset.description,
            "query": preset.query,
        }
        for preset in list_presets_for_command(command_id, user_presets=user_presets)
    ]

    return {
        "command": command_id,
        "cli": f"{cli_prefix} {' '.join(spec.path)}",
        "summary": _first_doc_line(spec.doc),
        "requires_auth": spec.client_attr is not None,
        "parameters": parameters,
        "returns": safe_json_schema(spec.return_type),
        "query_presets": query_presets,
    }
