"""`evalens config show | path | set`. Writes only the user config, never ./evalens.toml."""

import json
import tomllib
from typing import Annotated

import typer

from evalens.cli._core import (
    Fmt,
    emit_rows,
    err,
    handle_errors,
    local_config_path,
    out,
    pick_format,
    settings,
    usage,
    user_config_path,
)
from evalens.services import config

app = typer.Typer(help="Show and change settings.", no_args_is_help=True)


@app.command("show")
@handle_errors
def show_cmd(
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Every effective setting and where its value came from."""
    s = settings()
    rows = [
        {
            "key": v.key,
            "value": v.value if not hasattr(v.value, "__fspath__") else str(v.value),
            "source": v.source,
        }
        for v in s.values.values()
    ]
    emit_rows(rows, ["key", "value", "source"], pick_format(fmt, as_json))


@app.command("path")
@handle_errors
def path_cmd(
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """The user config file path (the file `config set` writes)."""
    if as_json:
        local = local_config_path()
        out(
            json.dumps(
                {
                    "user": str(user_config_path()),
                    "local": str(local) if local.is_file() else None,
                }
            )
        )
    else:
        out(str(user_config_path()))


@app.command("set")
@handle_errors
def set_cmd(
    key: Annotated[str, typer.Argument(metavar="KEY")],
    value: Annotated[str | None, typer.Argument(metavar="VALUE")] = None,
    unset: Annotated[
        bool, typer.Option("--unset", help="Remove KEY from the user config.")
    ] = False,
) -> None:
    """Set KEY to VALUE in the user config file (lists are comma-separated)."""
    config.get_setting(key)
    if unset == (value is not None):
        usage("give VALUE, or --unset to remove the key", fix=f"evalens config set {key} VALUE")
    path = user_config_path()
    data: dict[str, object] = {}
    if path.is_file():
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            usage(f"{path}: invalid TOML: {exc}", fix=f"fix or remove {path}")
    new = config.set_in(data, key, None if unset else value)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(config.dumps(new), encoding="utf-8")
    tmp.replace(path)
    err(f"evalens: wrote {path}")
    s = settings()
    v = s.values[key]
    if v.source != str(path):
        err(f"evalens: note: {key} is still taken from {v.source}, which outranks the user config")
