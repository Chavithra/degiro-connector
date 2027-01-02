"""JSON argument loading and schema helpers shared by all CLI namespaces."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

from pydantic import PydanticInvalidForJsonSchema, TypeAdapter

from degiro_connector.cli.files import read_text_file


def load_json_source(raw: str) -> Any:
    """Parse JSON given inline, as ``@file``, or as ``-`` for stdin."""
    if raw == "-":
        return json.loads(sys.stdin.read())
    if raw.startswith("@"):
        path_str = raw[1:]
        if not path_str:
            raise ValueError("JSON file reference '@' requires a file path.")
        return json.loads(read_text_file(Path(path_str).expanduser(), label="JSON"))
    return json.loads(raw)


def safe_json_schema(annotation: Any) -> dict[str, Any]:
    """Return a JSON Schema, or a placeholder for types that have none."""
    try:
        return TypeAdapter(annotation).json_schema()
    except PydanticInvalidForJsonSchema as exc:
        name = getattr(annotation, "__name__", repr(annotation))
        return {"type": "object", "title": name, "note": str(exc)}
