"""Run CLI commands as real child processes with stdin *closed* (docs/spec/quality.md).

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

from camdb.cli import app

#: Extra argv for commands whose bare invocation would be meaningless. The default
#: for every command is the bare command path, which must succeed or exit 2.
SMOKE_ARGS: dict[tuple[str, ...], list[list[str]]] = {
    ("version",): [[], ["--json"]],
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


def iter_invocations() -> Iterator[tuple[str, ...]]:
    """Every argv the no-prompt test runs: the bare group, then each command's smoke args."""
    yield ()
    for path in iter_command_paths():
        for extra in SMOKE_ARGS.get(path, [[]]):
            yield (*path, *extra)


def _close_stdin() -> None:  # runs in the child between fork and exec
    os.close(0)


def _closed_stdin_kwargs() -> dict[str, object]:
    if os.name == "posix":
        return {"preexec_fn": _close_stdin, "stdin": None}
    return {"stdin": subprocess.DEVNULL}  # pragma: no cover - Windows best effort


def run_python(args: Sequence[str], env: Mapping[str, str], timeout: float = 30.0) -> CliResult:
    """Run ``python *args`` as a child with stdin closed."""
    proc = subprocess.run(
        [sys.executable, *args],
        env=dict(env),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        **_closed_stdin_kwargs(),  # type: ignore[arg-type]
    )
    return CliResult(tuple(args), proc.returncode, proc.stdout, proc.stderr)


def run_cli(argv: Sequence[str], env: Mapping[str, str], timeout: float = 30.0) -> CliResult:
    """Run ``camdb *argv`` as a child with stdin closed."""
    result = run_python(["-m", "camdb", *argv], env, timeout)
    return CliResult(tuple(argv), result.returncode, result.stdout, result.stderr)
