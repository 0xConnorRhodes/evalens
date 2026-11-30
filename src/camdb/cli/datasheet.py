"""`camdb datasheet ...`: the datasheet cache (docs/spec/datasheets.md)."""

from typing import Annotated

import typer

from camdb.cli._core import connect, dump_json, handle_errors, out, require_yes, settings
from camdb.services import datasheets

app = typer.Typer(help="The datasheet cache.", no_args_is_help=True)


@app.command("prune")
@handle_errors
def prune_cmd(
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Confirm.")] = False,
    dry_run: Annotated[bool, typer.Option("-n", "--dry-run", help="Print what would go.")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Remove cached datasheets (rows and files) no camera references."""
    if not dry_run:
        require_yes(yes, "datasheet prune")
    s = settings()
    with connect(s) as conn:
        result = datasheets.prune(conn, s.path("datasheets_dir"), dry_run=dry_run)
    if as_json:
        out(dump_json(result))
    elif dry_run:
        out(f"would remove {result.rows} datasheet row(s) and {result.files} file(s)")
    else:
        out(f"removed {result.rows} datasheet row(s) and {result.files} file(s)")
