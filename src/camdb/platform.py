"""The one module allowed to make OS calls such as opening a file in a viewer.

Lint rules (TID251) ban ``webbrowser`` and ``os.startfile`` everywhere else.
Front ends call into this module; services never do.
"""

import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path


def open_url(url: str) -> bool:
    """Open ``url`` in the user's browser. Returns whether a browser was launched."""
    return webbrowser.open(url)


def open_path(path: Path) -> bool:
    """Open a file in its default application. Returns whether a viewer was launched."""
    if sys.platform == "win32":  # pragma: no cover - Windows is best effort
        os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606
        return True
    opener = shutil.which("open" if sys.platform == "darwin" else "xdg-open")
    if opener is None:
        return False
    subprocess.Popen(  # noqa: S603 - a fixed opener and a path we wrote
        [opener, str(path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return True
