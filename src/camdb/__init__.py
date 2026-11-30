"""CamDB: a local database of security camera specifications."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("camdb")
except PackageNotFoundError:  # pragma: no cover - running from a source tree without install
    __version__ = "0.0.0"
