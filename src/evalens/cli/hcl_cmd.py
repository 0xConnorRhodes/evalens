"""`evalens hcl sync | status`."""

from typing import Annotated

import typer

from evalens.cli._core import ObjFmt, connect, dump_json, err, handle_errors, out, settings
from evalens.services import hcl

app = typer.Typer(help="Verkada's hardware compatibility list (HCL) mirror.", no_args_is_help=True)


@app.command("sync")
@handle_errors
def sync_cmd(
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Fetch Verkada's HCL page and replace the mirror. Changes nothing on a parse failure."""
    s = settings()
    url = str(s["hcl.url"])
    err(f"evalens: fetching {url}")
    page = hcl.fetch_page(url)  # no transaction is held across the fetch
    entries = hcl.extract(page)
    with connect(s) as conn:
        result = hcl.replace_mirror(conn, entries, url)
    if as_json:
        out(dump_json(result))
        return
    out(
        f"synced {result.entries} HCL entries from {result.manufacturers} manufacturer(s)"
        f" ({result.listed} listed, {result.duplicates} duplicate(s))"
    )
    if result.manufacturers_created:
        out(f"new manufacturer(s): {', '.join(result.manufacturers_created)}")


@app.command("status")
@handle_errors
def status_cmd(
    fmt: Annotated[ObjFmt, typer.Option("--format")] = ObjFmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """When the mirror last synced, how many entries it holds, and whether reports will re-sync."""
    s = settings()
    max_age = int(str(s["hcl.max_age_days"]))
    with connect(s) as conn:
        st = hcl.status(conn, max_age)
    if as_json or fmt is ObjFmt.json:
        out(dump_json(st))
        return
    if not st.synced:
        out("HCL: never synced (reports sync it first; or run: evalens hcl sync)")
        return
    out(f"HCL: {st.entry_count} entries from {st.manufacturers} manufacturer(s)")
    out(f"synced: {st.synced_at} ({st.age_days} day(s) ago) from {st.source_url}")
    out(f"stale: {'yes' if st.stale else 'no'} (hcl.max_age_days = {st.max_age_days})")
