"""System information service (placeholder for M0)."""

from dataclasses import dataclass

from camdb import __version__, db


@dataclass(frozen=True, slots=True)
class VersionInfo:
    camdb: str
    sqlite: str


def version_info() -> VersionInfo:
    return VersionInfo(camdb=__version__, sqlite=db.sqlite_version())
