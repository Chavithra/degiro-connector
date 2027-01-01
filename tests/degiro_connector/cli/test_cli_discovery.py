"""CLI discovery, --help coverage, and isolation tests (zero network I/O)."""

from __future__ import annotations

import subprocess
import sys

import pytest
import requests

from degiro_connector.cli import main
from degiro_connector.cli.app import build_app
from degiro_connector.trading.operations import Operation

pytestmark = [pytest.mark.cli, pytest.mark.trading]


def _block_network(*args: object, **kwargs: object) -> None:
    raise AssertionError(f"Unexpected network call: {args} {kwargs}")


@pytest.fixture(scope="module")
def discovered_catalog():
    _, catalog = build_app()
    return catalog


@pytest.mark.parametrize("operation", list(Operation))
def test_every_operation_has_discovered_cli_command(
    operation: Operation,
    discovered_catalog,
) -> None:
    service_attr, method_name = operation.value.split(".", 1)
    expected_prefix = (
        service_attr.replace("_", "-"),
        method_name.replace("_", "-"),
    )
    matches = [path for path in discovered_catalog if path[:2] == expected_prefix]
    assert matches, f"No CLI command found for {operation.value} ({expected_prefix})"


def test_cli_does_not_import_polars_quotecast_or_legacy_api(
    discovered_catalog,
) -> None:
    code = (
        "import sys; "
        "from degiro_connector.cli.app import build_app; "
        "build_app(); "
        "forbidden = ['polars', 'degiro_connector.quotecast', "
        "'degiro_connector.trading.api']; "
        "loaded = [m for m in forbidden if m in sys.modules]; "
        "assert not loaded, f'Unexpectedly imported: {loaded}'"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert ("products", "search", "etfs") in discovered_catalog
    assert ("products", "search", "e-t-fs") not in discovered_catalog


def test_report_commands_preserve_format_flag_alongside_global_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    for cmd in ("get-account-report", "get-position-report"):
        rc = main(["account", cmd, "--help"])
        captured = capsys.readouterr()
        assert rc == 0
        assert "--format" in captured.out

    rc = main(["--help"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "--output" in captured.out
    assert "--query" in captured.out
    assert "--query-preset" in captured.out


def test_help_succeeds_for_root_groups_methods_and_variants(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(requests.Session, "request", _block_network)
    monkeypatch.setattr(requests.Session, "get", _block_network)
    monkeypatch.setattr(requests.Session, "post", _block_network)

    _, catalog = build_app()
    targets: set[tuple[str, ...]] = {
        (),
        ("setup",),
        ("config",),
        ("config", "show"),
        ("auth",),
        ("auth", "login"),
        ("auth", "status"),
        ("auth", "logout"),
        ("schema",),
    }
    for path in catalog:
        targets.add(path[:1])
        targets.add(path[:2])
        targets.add(path)

    for path in sorted(targets):
        rc = main([*path, "--help"])
        captured = capsys.readouterr()
        assert rc == 0, f"--help failed for {path}: {captured.err}"
        assert captured.out.strip(), f"Empty --help output for {path}"
