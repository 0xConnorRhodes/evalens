"""Store errors. Each message names what failed and how to fix it."""

from pathlib import Path


class StoreError(Exception):
    """Base class for expected database errors."""


class DatabaseTooNewError(StoreError):
    def __init__(self, path: Path, db_version: int, code_version: int) -> None:
        self.path = path
        self.db_version = db_version
        self.code_version = code_version
        super().__init__(
            f"database {path} is at schema v{db_version}, newer than this evalens "
            f"understands (v{code_version}); upgrade evalens: "
            "uv tool upgrade evalens"
        )


class MigrationError(StoreError):
    """A migration file set is malformed or a migration left the database inconsistent."""
