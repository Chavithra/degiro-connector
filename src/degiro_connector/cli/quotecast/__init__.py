"""Quotecast namespace sub-app plugin for ``degiro-connector quotecast``."""

from degiro_connector.cli.quotecast.app import build_quotecast_app
from degiro_connector.cli.quotecast.models import QuotecastCommandSpec

__all__ = [
    "QuotecastCommandSpec",
    "build_quotecast_app",
]
