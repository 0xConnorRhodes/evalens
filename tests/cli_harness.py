"""Run CLI commands as real child processes with stdin *closed*.

Closed, not empty: file descriptor 0 does not exist in the child, so ``sys.stdin``
is ``None`` and any attempt to prompt raises instead of reading EOF. On Windows,
where a pre-exec hook is unavailable, stdin is ``/dev/null`` (NUL) instead.
"""

import os
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

import typer

from evalens.cli import app

#: Argv suffixes per command. Every command also runs bare. All must succeed or
#: exit 2. They run against one shared data dir after SETUP, concurrently, so
#: they must not depend on each other's effects (each writer has its own target).
SAMPLE_SHEET = "sample.csv"
SAMPLE_ROWS = [["Manufacturer", "Model"], ["Axis", "P1"], ["Axis", "P2"], ["Hanwha", "X1"]]
SETUP: list[list[str]] = [
    ["import", SAMPLE_SHEET, "--spec", "rtsp"],
    ["manufacturer", "add", "Merge Me"],
]
SMOKE_ARGS: dict[tuple[str, ...], list[list[str]]] = {
    ("version",): [["--json"]],
    ("import",): [
        [SAMPLE_SHEET, "-n", "--spec", "rtsp"],
        [SAMPLE_SHEET, "--json", "--spec", "rtsp"],
    ],
    ("export",): [["-m", "axis"]],
    ("doctor",): [["--json"]],
    ("list",): [["--json"], ["-w", "resolution_mp>1"]],
    ("camera", "list"): [["--format", "csv"], ["--input", SAMPLE_SHEET]],
    ("camera", "show"): [["Axis", "P1"], ["Axis", "P1", "--json"]],
    ("camera", "add"): [["Sony", "NEW-1", "--set", "resolution_mp=2"]],
    ("camera", "set"): [["Hanwha", "X1", "--set", "notes=checked"]],
    ("camera", "history"): [["Axis", "P1", "--json"]],
    ("camera", "undo"): [["Hanwha", "X1"]],
    ("camera", "rm"): [["Axis", "P2", "-y"]],
    ("manufacturer", "list"): [["--json"]],
    ("manufacturer", "add"): [["Zenith"]],
    ("manufacturer", "alias"): [["Hikvision", "HIK"]],
    ("manufacturer", "merge"): [["Merge Me", "Axis"]],
    ("research", "queue"): [["--json"]],
    ("research", "request"): [["Axis", "P1", "--spec", "rtsp"]],
    ("research", "clear"): [["-n"]],
    ("research", "status"): [["--json"]],
    ("review", "list"): [["--json"]],
    ("review", "show"): [["Axis", "P1"]],
    ("review", "approve"): [["Hanwha", "X1"]],
    ("config", "show"): [["--json"]],
    ("config", "path"): [["--json"]],
    ("config", "set"): [["report.open", "false"]],
    ("db", "backup"): [],
    ("db", "check"): [["--json"]],
    ("hcl", "sync"): [["--json"]],
    ("hcl", "status"): [["--json"]],
    ("report", "bom"): [
        [SAMPLE_SHEET, "--spec", "rtsp", "--missing-mp", "2", "--replace", "hanwha"]
    ],
    ("report", "compatibility"): [[SAMPLE_SHEET, "--spec", "rtsp"]],
    ("report", "ccq"): [[SAMPLE_SHEET, "--spec", "rtsp", "-o", "form.xlsx"]],
    ("report", "equivalents"): [[SAMPLE_SHEET, "--spec", "rtsp", "--no-msrp"]],
}

#: Exit codes allowed with stdin closed: success, or a usage error.
ALLOWED_EXIT_CODES = frozenset({0, 2})


@dataclass(frozen=True)
class CliResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


def iter_command_paths() -> Iterator[tuple[str, ...]]:
    """Every leaf command path in the Typer app, e.g. ``("camera", "show")``."""
    root = typer.main.get_command(app)

    # Typer vendors its own click, so detect groups by shape rather than class.
    def walk(cmd: object, prefix: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
        subcommands = getattr(cmd, "commands", None)
        if isinstance(subcommands, dict):
            for name, sub in sorted(subcommands.items()):
                yield from walk(sub, (*prefix, name))
        else:
            yield prefix

    yield from walk(root, ())


def iter_group_paths() -> Iterator[tuple[str, ...]]:
    """Every command group, e.g. ``("camera",)``."""
    seen = set()
    for path in iter_command_paths():
        if len(path) > 1 and path[:-1] not in seen:
            seen.add(path[:-1])
            yield path[:-1]


def iter_invocations() -> Iterator[tuple[str, ...]]:
    """Every argv the no-prompt test runs: the root and each group bare, then every
    command bare and with its smoke args."""
    yield ()
    for path in iter_group_paths():
        if path == ("review",):
            continue  # bare `evalens review` starts the web UI server; it never exits
        yield path
    for path in iter_command_paths():
        if path == ("serve",):
            continue  # a foreground server, not a one-shot command; it never exits
        yield path
        for extra in SMOKE_ARGS.get(path, []):
            yield (*path, *extra)


def _close_stdin() -> None:  # runs in the child between fork and exec
    os.close(0)


def _closed_stdin_kwargs() -> dict[str, object]:
    if os.name == "posix":
        return {"preexec_fn": _close_stdin, "stdin": None}
    return {"stdin": subprocess.DEVNULL}  # pragma: no cover - Windows best effort


def run_python(
    args: Sequence[str],
    env: Mapping[str, str],
    timeout: float = 30.0,
    cwd: os.PathLike[str] | str | None = None,
) -> CliResult:
    """Run ``python *args`` as a child with stdin closed."""
    proc = subprocess.run(
        [sys.executable, *args],
        env=dict(env),
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        **_closed_stdin_kwargs(),  # type: ignore[arg-type]
    )
    return CliResult(tuple(args), proc.returncode, proc.stdout, proc.stderr)


def run_cli(
    argv: Sequence[str],
    env: Mapping[str, str],
    timeout: float = 30.0,
    cwd: os.PathLike[str] | str | None = None,
) -> CliResult:
    """Run ``evalens *argv`` as a child with stdin closed."""
    result = run_python(["-m", "evalens", *argv], env, timeout, cwd)
    return CliResult(tuple(argv), result.returncode, result.stdout, result.stderr)
