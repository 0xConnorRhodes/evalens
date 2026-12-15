"""Evalens: custom agent harness for research and comparing security cameras."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("evalens")
except PackageNotFoundError:  # pragma: no cover - running from a source tree without install
    __version__ = "0.0.0"
