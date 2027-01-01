from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("degiro-connector")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "4.0.0"

__all__ = ["__version__"]
