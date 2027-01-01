"""Autouse environment isolation and network block-guard for CLI tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_cli_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Scrub host DEGIRO_* env vars (except DEGIRO_NETWORK_*) and isolate config."""
    for key in list(os.environ):
        if key.startswith("DEGIRO_") and not key.startswith("DEGIRO_NETWORK_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(tmp_path / "isolated-cfg"))


@pytest.fixture(autouse=True)
def _cli_network_block_guard(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-raise API block errors in CLI network tests so the root guard halts runs."""
    if request.node.get_closest_marker("network") is None:
        return

    from degiro_connector.cli import app as cli_app
    from degiro_connector.core.exceptions import (
        CaptchaRequiredError,
        DeGiroHTTPError,
        MaintenanceError,
    )

    real_emit_error = cli_app.emit_error

    def _guarded_emit_error(exc: Exception) -> int:
        if isinstance(exc, (CaptchaRequiredError, MaintenanceError)) or (
            isinstance(exc, DeGiroHTTPError) and exc.status_code == 429
        ):
            raise exc
        return real_emit_error(exc)

    monkeypatch.setattr(cli_app, "emit_error", _guarded_emit_error)
