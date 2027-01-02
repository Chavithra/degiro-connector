"""Atomic file writes and private-file helpers shared by all CLI namespaces."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import Any


def write_atomic(path: Path, data: bytes, *, mode: int | None = None) -> None:
    """Replace ``path`` with ``data`` in one step; its parent must exist."""
    handle = tempfile.NamedTemporaryFile(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent, delete=False
    )
    tmp_path = Path(handle.name)
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None and os.name == "posix":
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _ensure_private_dir(path: Path) -> None:
    missing: list[Path] = []
    current = path
    while not current.exists():
        missing.append(current)
        parent = current.parent
        if parent == current:
            break
        current = parent
    for part in reversed(missing):
        try:
            part.mkdir(mode=0o700)
        except FileExistsError:
            continue
        if os.name == "posix":
            os.chmod(part, 0o700)


def write_config_file(path: Path, text: str, *, mode: int = 0o600) -> None:
    """Atomically write a config file, creating its directory as ``0700``."""
    _ensure_private_dir(path.parent)
    write_atomic(path, text.encode("utf-8"), mode=mode)


def read_text_file(
    path: Path, *, label: str, error: type[ValueError] = ValueError
) -> str:
    """Read UTF-8 text, raising *error* with the file name if it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise error(f"Cannot read {label} file {path}: {exc}") from exc


def load_json_dict(
    path: Path, *, label: str, error: type[ValueError] = ValueError
) -> dict[str, Any]:
    """Load a JSON object, raising *error* with the file name if it is not one."""
    text = read_text_file(path, label=label, error=error)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise error(f"Invalid JSON in {label} file {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise error(f"Expected JSON object in {label} file {path}.")
    return data


def delete_file(path: Path) -> bool:
    """Delete ``path`` if it exists; return True if removed."""
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def prompt_stderr(prompt: str) -> str:
    """Write an interactive prompt to stderr so stdout stays machine-readable."""
    sys.stderr.write(prompt)
    sys.stderr.flush()
    return input()


def warn_if_insecure_perms(path: Path) -> None:
    """Warn on stderr when a secret file is readable by other users."""
    if os.name != "posix" or not path.exists():
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077 != 0:
        sys.stderr.write(
            f"Warning: {path} has overly permissive mode {oct(mode)}; "
            "recommended chmod 600.\n"
        )
