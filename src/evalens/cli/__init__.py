"""Typer CLI. Imports the service layer, plus evalens.agent for `research run`.

Prompts only for research spec selection and its confirmation, and only
on a real terminal. Non-TTY and --json runs never prompt.

stdout carries data; stderr carries progress and logs. Exit codes: 0 ok,
1 runtime failure, 2 usage or config error, 3 completed with unmatched rows
under ``--strict`` (reports).
"""

import json
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import typer

from evalens.cli import (
    camera,
    config_cmd,
    datasheet,
    db_cmd,
    doctor,
    hcl_cmd,
    manufacturer,
    report,
    research,
    review,
    transfer,
)
from evalens.cli import (
    serve as serve_mod,
)
from evalens.cli._core import STATE
from evalens.services import system

app = typer.Typer(
    name="evalens",
    help="Camera spec database.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def _root(
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", metavar="PATH", help="Data directory (setting data_dir)."),
    ] = None,
    verbose: Annotated[
        bool, typer.Option("-v", "--verbose", help="Print tracebacks of unexpected errors.")
    ] = False,
) -> None:
    """Camera spec database."""
    STATE.data_dir_flag = data_dir
    STATE.verbose = verbose


@app.command()
def version(as_json: bool = typer.Option(False, "--json", help="Print JSON.")) -> None:
    """Print the evalens and SQLite versions."""
    info = system.version_info()
    if as_json:
        print(json.dumps(asdict(info)))
    else:
        print(f"evalens {info.evalens} (sqlite {info.sqlite})")


app.command("import")(transfer.import_cmd)
app.command("export")(transfer.export_cmd)
app.command("doctor")(doctor.doctor_cmd)
app.command("serve")(serve_mod.serve_cmd)
app.command("list", help="Alias of `evalens camera list`.")(camera.list_cmd)
app.add_typer(camera.app, name="camera")
app.add_typer(manufacturer.app, name="manufacturer")
app.add_typer(research.app, name="research")
app.add_typer(datasheet.app, name="datasheet")
app.add_typer(review.app, name="review")
app.add_typer(config_cmd.app, name="config")
app.add_typer(db_cmd.app, name="db")
app.add_typer(report.app, name="report")
app.add_typer(hcl_cmd.app, name="hcl")


def main() -> None:
    app()
