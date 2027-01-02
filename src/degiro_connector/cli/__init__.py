"""Optional command-line interface for degiro-connector."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``degiro-connector`` console script."""
    try:
        from degiro_connector.cli.app import run_cli
    except ModuleNotFoundError as exc:
        if exc.name is not None and exc.name.split(".", 1)[0] in (
            "cyclopts",
            "jmespath",
            "rich",
        ):
            sys.stderr.write(
                "CLI dependencies are not installed. "
                'Install with: pip install "degiro-connector[cli]"\n'
            )
            return 2
        raise
    return run_cli(argv)


__all__ = ["main"]
