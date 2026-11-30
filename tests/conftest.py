import os
from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture
def isolated_home(tmp_path: Path) -> Iterator[dict[str, str]]:
    """Environment for a child process whose config/data dirs are an empty temp tree."""
    home = tmp_path / "home"
    home.mkdir()
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CAMDB_", "ANTHROPIC_", "CLAUDE", "XDG_"))
    }
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / ".local" / "share"),
        XDG_STATE_HOME=str(home / ".local" / "state"),
        XDG_CACHE_HOME=str(home / ".cache"),
        NO_COLOR="1",
        COLUMNS="120",
    )
    yield env
