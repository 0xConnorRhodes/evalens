"""System information service (placeholder for M0)."""

from dataclasses import dataclass

from evalens import __version__, db


@dataclass(frozen=True, slots=True)
class VersionInfo:
    evalens: str
    sqlite: str


def version_info() -> VersionInfo:
    return VersionInfo(evalens=__version__, sqlite=db.sqlite_version())
