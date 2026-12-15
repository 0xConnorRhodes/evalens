"""Shared CLI plumbing: settings at the edge, the connection, errors, and output.

Settings are resolved here, once per command, from flags, the environment,
``./evalens.toml``, the user config file, and defaults, and passed into the
services. Errors follow the error contract: expected errors print what
failed plus the fix; unexpected errors print a summary line, the raw
exception, and the log file holding the traceback (``-v`` prints it inline).
"""

import csv
import functools
import io
import json
import os
import sys
import tomllib
import traceback
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, is_dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, NoReturn

import platformdirs
import typer

from evalens import platform
from evalens.services import config, db_errors, store
from evalens.services.errors import ServiceError, UsageError
from evalens.services.fields import FieldValueError

APP_NAME = "evalens"


class Fmt(StrEnum):
    table = "table"
    json = "json"
    csv = "csv"


class ObjFmt(StrEnum):
    table = "table"
    json = "json"


@dataclass
class State:
    data_dir_flag: Path | None = None
    verbose: bool = False
    log_dir: Path | None = None


STATE = State()


def err(line: str) -> None:
    typer.echo(line, err=True)


def out(line: str = "") -> None:
    typer.echo(line)


# ------------------------------------------------------------------ settings


def user_config_path() -> Path:
    new = Path(platformdirs.user_config_dir(APP_NAME, appauthor=False))
    legacy = Path(platformdirs.user_config_dir(platform.LEGACY_APP_NAME, appauthor=False))
    return platform.migrate_legacy_dir(new, legacy) / config.USER_CONFIG_NAME


def local_config_path() -> Path:
    path = Path.cwd() / config.LOCAL_CONFIG_NAME
    if not path.is_file():
        legacy = Path.cwd() / config.LEGACY_LOCAL_CONFIG_NAME
        if legacy.is_file():
            return legacy
    return path


def default_data_dir() -> Path:
    new = Path(platformdirs.user_data_dir(APP_NAME, appauthor=False))
    legacy = Path(platformdirs.user_data_dir(platform.LEGACY_APP_NAME, appauthor=False))
    return platform.migrate_legacy_dir(new, legacy)


def _read_toml(path: Path) -> config.ConfigFile | None:
    if not path.is_file():
        return None
    try:
        return config.ConfigFile(path, tomllib.loads(path.read_text(encoding="utf-8")))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise UsageError(f"{path}: invalid TOML: {exc}", fix=f"fix or remove {path}") from None


def _environment() -> dict[str, str]:
    """Environment for settings: EVALENS_*, plus CAMDB_* as a legacy fallback.

    A CAMDB_X variable still counts when its EVALENS_X twin is unset, so a
    data dir or other setting exported under the pre-rename name keeps
    working. New setups use EVALENS_*.
    """
    env = {k: v for k, v in os.environ.items() if k.startswith("EVALENS_")}
    for key, value in os.environ.items():
        if key.startswith("CAMDB_"):
            env.setdefault("EVALENS_" + key.removeprefix("CAMDB_"), value)
    return env


def settings(flags: Mapping[str, object] | None = None) -> config.Settings:
    merged: dict[str, object] = {"data_dir": STATE.data_dir_flag}
    merged.update({k: v for k, v in (flags or {}).items() if v not in (None, [], "")})
    env = _environment()
    resolved = config.resolve(
        flags=merged,
        env=env,
        local=_read_toml(local_config_path()),
        user=_read_toml(user_config_path()),
        defaults={"data_dir": default_data_dir()},
    )
    STATE.log_dir = resolved.path("data_dir") / "logs"
    for entry in resolved.unknown:
        err(f"evalens: warning: unknown setting ignored: {entry}")
    return resolved


@contextmanager
def connect(s: config.Settings) -> Iterator[Any]:
    conn = store.open_store(store.db_path(s.path("data_dir")), notify=err)
    try:
        yield conn
    finally:
        conn.close()


# ------------------------------------------------------------------ errors


def usage(message: str, fix: str | None = None) -> NoReturn:
    raise UsageError(message, fix)


def _log_unexpected(exc: BaseException) -> Path | None:
    log_dir = STATE.log_dir or default_data_dir() / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "evalens.log"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"--- {datetime.now(UTC).isoformat()} evalens {' '.join(sys.argv[1:])}\n")
            fh.write("".join(traceback.format_exception(exc)))
        return path
    except OSError:
        return None


def _render_expected(exc: ServiceError) -> None:
    err(f"evalens: error: {exc.message}")
    if exc.fix:
        err(f"evalens: fix: {exc.fix}")


def handle_errors[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """Map service errors to exit codes: usage 2, expected runtime 1, unexpected 1 + log."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return func(*args, **kwargs)
        except typer.Exit:
            raise
        except UsageError as exc:
            _render_expected(exc)
            raise typer.Exit(2) from None
        except FieldValueError as exc:
            err(f"evalens: error: {exc}")
            raise typer.Exit(2) from None
        except ServiceError as exc:
            _render_expected(exc)
            raise typer.Exit(1) from None
        except db_errors.STORE_ERRORS as exc:
            err(f"evalens: error: {exc}")
            raise typer.Exit(1) from None
        except KeyboardInterrupt:
            err("evalens: interrupted")
            raise typer.Exit(130) from None
        except Exception as exc:
            log = _log_unexpected(exc)
            err("evalens: unexpected error (please send this text when reporting it)")
            err(f"{type(exc).__name__}: {exc}")
            if STATE.verbose:
                err("".join(traceback.format_exception(exc)).rstrip())
            if log is not None:
                err(f"full traceback: {log}")
            raise typer.Exit(1) from None

    return wrapper


def require_yes(yes: bool, what: str) -> None:
    if not yes:
        usage(f"{what} is destructive and needs confirmation", fix="add -y (evalens never asks)")


# ------------------------------------------------------------------ output


def plain(value: object) -> object:
    """Dataclasses and paths to JSON-ready values."""
    if is_dataclass(value) and not isinstance(value, type):
        return plain(asdict(value))
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    return value


def as_dict(value: object) -> dict[str, object]:
    d = plain(value)
    if not isinstance(d, dict):
        raise TypeError(f"expected a record, got {type(value).__name__}")
    return d


def records(values: Sequence[object]) -> list[Mapping[str, object]]:
    return [as_dict(v) for v in values]


def dump_json(value: object) -> str:
    return json.dumps(plain(value), indent=2, ensure_ascii=False)


def cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ",".join(str(v) for v in value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def table_text(rows: Sequence[Mapping[str, object]], columns: Sequence[str]) -> str:
    grid = [list(columns)] + [[cell(r.get(c)) for c in columns] for r in rows]
    widths = [max(len(row[i]) for row in grid) for i in range(len(columns))]
    lines = [
        "  ".join(v.ljust(w) for v, w in zip(row, widths, strict=True)).rstrip() for row in grid
    ]
    return "\n".join(lines)


def csv_text(rows: Sequence[Mapping[str, object]], columns: Sequence[str]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(columns)
    for r in rows:
        writer.writerow([cell(r.get(c)) for c in columns])
    return buf.getvalue().rstrip("\n")


def emit_rows(
    rows: Sequence[Mapping[str, object]],
    columns: Sequence[str],
    fmt: Fmt,
    output: Path | None = None,
    empty: str = "nothing to show",
) -> None:
    """Render a list: table/csv over ``columns``; JSON as the list of row objects."""
    if fmt is Fmt.json:
        text = dump_json([{c: r.get(c) for c in columns} for r in rows])
    elif not rows and fmt is Fmt.table:
        err(f"evalens: {empty}")
        return
    elif fmt is Fmt.csv:
        text = csv_text(rows, columns)
    else:
        text = table_text(rows, columns)
    if output is not None:
        output.write_text(text + "\n", encoding="utf-8")
        err(f"evalens: wrote {len(rows)} row(s) to {output}")
    else:
        out(text)


def pick_format(fmt: Any, as_json: bool) -> Any:
    return type(fmt)("json") if as_json else fmt


def split_csv(values: Sequence[str] | None) -> list[str]:
    outv: list[str] = []
    for v in values or []:
        outv.extend(p.strip() for p in v.split(",") if p.strip())
    return outv
