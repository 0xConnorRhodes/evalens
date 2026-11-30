"""Typer CLI. Imports only camdb.services. Never prompts (docs/spec/cli.md)."""

import json
from dataclasses import asdict

import typer

from camdb.services import system

app = typer.Typer(
    name="camdb",
    help="Camera spec database.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def _root() -> None:
    """Camera spec database."""


@app.command()
def version(as_json: bool = typer.Option(False, "--json", help="Print JSON.")) -> None:
    """Print the camdb and SQLite versions."""
    info = system.version_info()
    if as_json:
        print(json.dumps(asdict(info)))
    else:
        print(f"camdb {info.camdb} (sqlite {info.sqlite})")


def main() -> None:
    app()
