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
        "trading",
        service_attr.replace("_", "-"),
        method_name.replace("_", "-"),
    )
    matches = [path for path in discovered_catalog if path[:3] == expected_prefix]
    assert matches, f"No CLI command found for {operation.value} ({expected_prefix})"


def test_cli_does_not_import_legacy_api(
    discovered_catalog,
) -> None:
    code = (
        "import sys; "
        "from degiro_connector.cli.app import build_app; "
        "build_app(); "
        "forbidden = ['degiro_connector.trading.api']; "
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
    assert ("trading", "products", "search", "etfs") in discovered_catalog
    assert ("trading", "products", "search", "e-t-fs") not in discovered_catalog


def test_report_commands_preserve_format_flag_alongside_global_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    for cmd in ("get-account-report", "get-position-report"):
        rc = main(["trading", "account", cmd, "--help"])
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
        ("trading",),
        ("trading", "config-setup"),
        ("trading", "config-clear"),
        ("trading", "config-show"),
        ("trading", "auth"),
        ("trading", "auth", "login"),
        ("trading", "auth", "status"),
        ("trading", "auth", "logout"),
        ("trading", "schema"),
    }
    for path in catalog:
        for i in range(1, len(path) + 1):
            targets.add(path[:i])

    for path in sorted(targets):
        rc = main([*path, "--help"])
        captured = capsys.readouterr()
        assert rc == 0, f"--help failed for {path}: {captured.err}"
        assert captured.out.strip(), f"Empty --help output for {path}"


def test_run_cli_exit_code_paths(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import cyclopts
    from degiro_connector.cli.app import run_cli

    class _BoomApp:
        def __init__(self, exc: BaseException) -> None:
            self._exc = exc

        def meta(self, _args: list[str]) -> None:
            raise self._exc

    for exc, expected_rc in [
        (SystemExit(None), 0),
        (SystemExit(7), 7),
        (SystemExit("fatal message"), 1),
        (KeyboardInterrupt(), 130),
        (cyclopts.CycloptsError("bad opt"), 2),
        (RuntimeError("unexpected"), 1),
    ]:
        monkeypatch.setattr(
            "degiro_connector.cli.app.build_app",
            lambda e=exc: (_BoomApp(e), {}),
        )
        assert run_cli(["trading"]) == expected_rc
    err = capsys.readouterr().err
    assert "fatal message" in err
    assert "bad opt" in err
    assert "unexpected" in err


def test_normalize_enum_value_covers_member_str_int_and_fallback() -> None:
    from degiro_connector.cli.trading.reflect import _normalize_enum_value
    from degiro_connector.trading.models.order import TimeType

    assert (
        _normalize_enum_value(TimeType, TimeType.GOOD_TILL_DAY)
        is TimeType.GOOD_TILL_DAY
    )
    assert _normalize_enum_value(TimeType, "good-till-day") is TimeType.GOOD_TILL_DAY
    assert _normalize_enum_value(TimeType, "1") is TimeType.GOOD_TILL_DAY
    assert _normalize_enum_value(TimeType, 1) is TimeType.GOOD_TILL_DAY
    assert _normalize_enum_value(TimeType, True) is True
    assert _normalize_enum_value(TimeType, 999) == 999


def test_every_service_cli_command_maps_to_operation(discovered_catalog) -> None:
    for path, spec in discovered_catalog.items():
        if path[0] != "trading" or spec.client_attr is None:
            continue
        op_name = f"{spec.client_attr}.{spec.method_name}"
        op = Operation(op_name)
        assert op.value == op_name


def test_execute_spec_fails_closed_on_unmapped_operation() -> None:
    from degiro_connector.cli.trading.reflect import CommandSpec, _execute_spec
    from degiro_connector.cli.trading.runtime import make_default_context

    synthetic = CommandSpec(
        path=("account", "unmapped"),
        client_attr="account",
        method_name="does_not_exist_op",
        callable_obj=lambda: None,
        params=[],
        param_types={},
        return_type=None,
        doc=None,
    )
    with pytest.raises(RuntimeError, match="not mapped to an Operation"):
        _execute_spec(synthetic, {}, make_default_context())
