"""Generic runtime reflection from TradingClient services to Cyclopts apps."""

from __future__ import annotations

import copy
import functools
import inspect
import json
import operator
import re
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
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
    PydanticInvalidForJsonSchema,
    TypeAdapter,
    create_model,
)

from degiro_connector.cli.output import emit_result, validate_output_options
from degiro_connector.cli.presets import list_presets_for_command, load_user_presets
from degiro_connector.cli.runtime import CliContext, get_context, open_trading_client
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


def _is_enum_type(annotation: Any) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, Enum)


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


def _make_enum_normalizer(enum_cls: type[Enum]) -> Callable[[Any], Any]:
    def _normalize(value: Any) -> Any:
        if isinstance(value, enum_cls):
            return value
        if isinstance(value, str):
            for member in enum_cls:
                if str(member.value) == value:
                    return member
            norm = value.upper().replace("-", "_")
            if norm in enum_cls.__members__:
                return enum_cls.__members__[norm]
        elif isinstance(value, int) and not isinstance(value, bool):
            for member in enum_cls:
                if member.value == value:
                    return member
        return value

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


def _load_json_source(raw: str) -> Any:
    if raw == "-":
        return json.loads(sys.stdin.read())
    if raw.startswith("@"):
        path_str = raw[1:]
        if not path_str:
            raise ValueError("JSON file reference '@' requires a file path.")
        try:
            text = Path(path_str).expanduser().read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"Cannot read JSON file '{path_str}': {exc}") from exc
        return json.loads(text)
    return json.loads(raw)


def _json_list_converter(type_: Any, tokens: list[Token]) -> Any:
    if len(tokens) == 1:
        parsed = _load_json_source(tokens[0].value)
    else:
        parsed = [_load_json_source(t.value) for t in tokens]
    return TypeAdapter(type_).validate_python(parsed)


def _is_list_of_scalars(annotation: Any) -> bool:
    base, _ = _unwrap_optional(annotation)
    if get_origin(base) is list:
        args = get_args(base)
        return len(args) == 1 and not _is_model_type(args[0])
    return False


def _make_proxy(spec: CommandSpec) -> Callable[..., Any]:
    real_models: dict[str, tuple[type[BaseModel], bool]] = {}
    new_params: list[inspect.Parameter] = []
    model_param_count = sum(
        1
        for p in spec.params
        if _is_model_type(_unwrap_optional(spec.param_types.get(p.name, Any))[0])
    )

    for p in spec.params:
        ann = spec.param_types.get(p.name, Any)
        base_ann, is_opt = _unwrap_optional(ann)
        default = p.default
        kind = p.kind

        if _is_model_type(base_ann) and model_param_count == 1:
            cli_model = _make_cli_model(base_ann)
            real_models[p.name] = (base_ann, is_opt)
            needs_none_default = is_opt or _all_fields_optional(cli_model)
            if needs_none_default:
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

        new_params.append(
            inspect.Parameter(
                name=p.name,
                kind=kind,
                default=default,
                annotation=ann,
            )
        )

    sig = inspect.Signature(new_params)
    accepts_timeout = "request_timeout" in sig.parameters

    def _runner(*args: Any, **kwargs: Any) -> Any:
        ctx = get_context()
        bound = sig.bind(*args, **kwargs)
        explicit_timeout = "request_timeout" in bound.arguments
        bound.apply_defaults()
        call_kwargs = dict(bound.arguments)

        for name, (real_cls, orig_is_opt) in real_models.items():
            val = call_kwargs.get(name)
            if val is None and not orig_is_opt:
                call_kwargs[name] = real_cls.model_validate({})
            else:
                call_kwargs[name] = _unwrap_model_arg(val, real_cls)

        if accepts_timeout and (
            not explicit_timeout or call_kwargs.get("request_timeout") is None
        ):
            call_kwargs["request_timeout"] = ctx.request_timeout

        _invoke_spec(spec, call_kwargs, ctx)

    _runner.__signature__ = sig  # type: ignore[attr-defined]
    _runner.__annotations__ = {
        p.name: p.annotation for p in new_params
    } | {"return": Any}
    _runner.__doc__ = spec.doc
    _runner.__name__ = spec.method_name
    return _runner


def _invoke_spec(
    spec: CommandSpec,
    call_kwargs: dict[str, Any],
    ctx: CliContext,
) -> Any:
    command_id = ".".join(spec.path)
    validate_output_options(ctx, command_id=command_id)
    result = _execute_spec(spec, call_kwargs, ctx)
    emit_result(result, ctx=ctx, command_id=command_id)
    return result


def _execute_spec(
    spec: CommandSpec,
    call_kwargs: dict[str, Any],
    ctx: CliContext,
) -> Any:
    if spec.client_attr is None:
        return spec.callable_obj(**call_kwargs)

    with open_trading_client(ctx) as client:
        service = getattr(client, spec.client_attr)
        return getattr(service, spec.method_name)(**call_kwargs)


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
    union_target = next(
        (
            (p.name, members)
            for p in params
            if (members := _model_union_members(hints.get(p.name)))
        ),
        None,
    )

    if union_target is None:
        path = (*group_path, cmd_name)
        param_types = {p.name: hints.get(p.name, Any) for p in params}
        spec = CommandSpec(
            path=path,
            client_attr=client_attr,
            method_name=method_name,
            callable_obj=func,
            params=params,
            param_types=param_types,
            return_type=return_type,
            doc=func.__doc__,
        )
        catalog[path] = spec
        target_app.command(_make_proxy(spec), name=cmd_name)
        return

    param_name, members = union_target
    sub_app = cyclopts.App(
        name=cmd_name,
        help=_first_doc_line(func.__doc__) or f"{' '.join(group_path)} {cmd_name}",
    )
    for model_cls in members:
        v_name = _variant_name(model_cls)
        path = (*group_path, cmd_name, v_name)
        param_types = {
            p.name: (model_cls if p.name == param_name else hints.get(p.name, Any))
            for p in params
        }
        spec = CommandSpec(
            path=path,
            client_attr=client_attr,
            method_name=method_name,
            callable_obj=func,
            params=params,
            param_types=param_types,
            return_type=return_type,
            doc=model_cls.__doc__ or func.__doc__,
        )
        catalog[path] = spec
        sub_app.command(_make_proxy(spec), name=v_name)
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


def invoke_command_with_json(
    spec: CommandSpec,
    raw_json: str,
    ctx: CliContext,
) -> Any:
    """Validate a JSON payload against ``spec`` and invoke the target callable."""
    payload = _load_json_source(raw_json)
    call_kwargs: dict[str, Any] = {}

    if len(spec.params) == 1:
        only = spec.params[0]
        p_type = spec.param_types[only.name]
        if isinstance(payload, dict) and set(payload.keys()) == {only.name}:
            raw_val = payload[only.name]
        else:
            raw_val = payload
        call_kwargs[only.name] = TypeAdapter(p_type).validate_python(raw_val)
    elif len(spec.params) == 0:
        if payload not in (None, {}):
            raise ValueError(
                f"Command '{' '.join(spec.path)}' accepts no parameters."
            )
    else:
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
        for p in spec.params:
            if p.name in payload:
                p_type = spec.param_types[p.name]
                call_kwargs[p.name] = TypeAdapter(p_type).validate_python(
                    payload[p.name]
                )
            elif p.default is inspect.Parameter.empty:
                raise ValueError(
                    f"Missing required JSON parameter '{p.name}' "
                    f"for '{' '.join(spec.path)}'."
                )

    if "request_timeout" in spec.param_types and (
        "request_timeout" not in call_kwargs
        or call_kwargs["request_timeout"] is None
    ):
        call_kwargs["request_timeout"] = ctx.request_timeout

    return _invoke_spec(spec, call_kwargs, ctx)


def _safe_json_schema(annotation: Any) -> dict[str, Any]:
    try:
        return TypeAdapter(annotation).json_schema()
    except PydanticInvalidForJsonSchema as exc:
        name = getattr(annotation, "__name__", repr(annotation))
        return {"type": "object", "title": name, "note": str(exc)}


def build_schema_output(
    catalog: dict[tuple[str, ...], CommandSpec],
    target: str | None = None,
    *,
    query_presets_file: Path | None = None,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Return a command index or Pydantic JSON Schema for one command."""
    if target is None:
        return [
            {
                "command": ".".join(path),
                "cli": f"degiro-connector {' '.join(path)}",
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
            "Run 'degiro-connector schema' to list available commands."
        )

    parameters: dict[str, Any] = {}
    for p in spec.params:
        schema = _safe_json_schema(spec.param_types[p.name])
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
        "cli": f"degiro-connector {' '.join(spec.path)}",
        "summary": _first_doc_line(spec.doc),
        "requires_auth": spec.client_attr is not None,
        "parameters": parameters,
        "returns": _safe_json_schema(spec.return_type),
        "query_presets": query_presets,
    }
