"""Autouse environment and config-directory isolation for all CLI tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_cli_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Scrub host DEGIRO_* env vars and point XDG/config paths to tmp_path."""
    for key in list(os.environ):
        if key.startswith("DEGIRO_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(tmp_path / "isolated-cfg"))
