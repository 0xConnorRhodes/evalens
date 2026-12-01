"""`camdb serve`: launch the web UI process in the foreground.

The CLI and the web UI are independent front ends (import-linter layers),
so serve starts `python -m camdb.web` as a child process and waits on it.
"""

import subprocess
import sys
from typing import Annotated

import typer

from camdb.cli._core import handle_errors, settings


@handle_errors
def serve_cmd(
    port: Annotated[int, typer.Option("--port", help="Port (default 8765).")] = 8765,
    host: Annotated[str, typer.Option("--host", help="Bind address.")] = "127.0.0.1",
    open_: Annotated[bool, typer.Option("--open/--no-open", help="Open the browser.")] = True,
) -> None:
    """The web UI, in the foreground."""
    s = settings()
    argv = [
        sys.executable,
        "-m",
        "camdb.web",
        "--host",
        host,
        "--port",
        str(port),
        "--data-dir",
        str(s.path("data_dir")),
        "--datasheets-dir",
        str(s.path("datasheets_dir")),
    ]
    if not open_:
        argv.append("--no-open")
    code = subprocess.call(argv)  # noqa: S603 - fixed argv, no shell
    if code:
        raise typer.Exit(code)
