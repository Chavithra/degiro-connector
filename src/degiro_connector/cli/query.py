"""JMESPath query engine and formatting error definitions for the CLI."""

from __future__ import annotations

from typing import Any

import jmespath
import jmespath.exceptions
import jmespath.functions


class OutputFormatError(ValueError):
    """Raised when an output format, query, preset, or column option is invalid."""


class _CustomFunctions(jmespath.functions.Functions):
    """JMESPath function extensions tailored for DEGIRO JSON payloads."""

    @jmespath.functions.signature({"types": ["object"]})
    def _func_entries(self, obj: dict[str, Any]) -> list[dict[str, Any]]:
        """Convert a JSON object into a list of ``{"key": k, "value": v}`` rows."""
        return [{"key": key, "value": value} for key, value in obj.items()]


_JMESPATH_OPTIONS = jmespath.Options(custom_functions=_CustomFunctions())


def compile_query(expression: str, *, label: str = "--query") -> Any:
    """Validate and compile a JMESPath expression."""
    stripped = expression.strip()
    if not stripped:
        raise OutputFormatError("Query expression cannot be empty.")
    try:
        return jmespath.compile(stripped)
    except jmespath.exceptions.JMESPathError as exc:
        raise OutputFormatError(f"Invalid {label} expression: {exc}") from exc


def evaluate_compiled_query(compiled: Any, data: Any) -> Any:
    """Evaluate a pre-compiled JMESPath expression against JSON-native ``data``."""
    try:
        return compiled.search(data, options=_JMESPATH_OPTIONS)
    except jmespath.exceptions.JMESPathError as exc:
        raise OutputFormatError(f"Invalid --query expression: {exc}") from exc


def evaluate_query(expression: str, data: Any) -> Any:
    """Evaluate a JMESPath expression against JSON-native ``data``."""
    return evaluate_compiled_query(compile_query(expression), data)
