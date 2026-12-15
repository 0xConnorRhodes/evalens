"""`evalens serve` and bare `evalens review`: launch the web UI process.

The CLI and the web UI are independent front ends (import-linter layers),
so serving starts `python -m evalens.web` as a child process and waits on it.
"""

import subprocess
import sys
from typing import Annotated

import typer

from evalens.cli._core import handle_errors, settings


def launch_ui(
    start_path: str = "/",
    *,
    port: int = 8765,
    host: str = "127.0.0.1",
    open_: bool = True,
) -> None:
    """Run the web UI in the foreground, opened at ``start_path``."""
    s = settings()
    argv = [
        sys.executable,
        "-m",
        "evalens.web",
        "--host",
        host,
        "--port",
        str(port),
        "--data-dir",
        str(s.path("data_dir")),
        "--datasheets-dir",
        str(s.path("datasheets_dir")),
        "--start-path",
        start_path,
    ]
    if not open_:
        argv.append("--no-open")
    code = subprocess.call(argv)  # noqa: S603 - fixed argv, no shell
    if code:
        raise typer.Exit(code)


@handle_errors
def serve_cmd(
    port: Annotated[int, typer.Option("--port", help="Port (default 8765).")] = 8765,
    host: Annotated[str, typer.Option("--host", help="Bind address.")] = "127.0.0.1",
    open_: Annotated[bool, typer.Option("--open/--no-open", help="Open the browser.")] = True,
) -> None:
    """The web UI, in the foreground."""
    launch_ui("/", port=port, host=host, open_=open_)
