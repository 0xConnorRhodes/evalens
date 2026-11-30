"""No-prompt rule: every CLI command, run with stdin closed, succeeds or exits 2."""

import json

import pytest

from tests.cli_harness import (
    ALLOWED_EXIT_CODES,
    iter_command_paths,
    iter_invocations,
    run_cli,
)


def test_harness_discovers_commands() -> None:
    assert ("version",) in set(iter_command_paths())


@pytest.mark.parametrize("argv", list(iter_invocations()), ids=lambda a: " ".join(a) or "<root>")
def test_command_with_stdin_closed(argv: tuple[str, ...], isolated_home: dict[str, str]) -> None:
    result = run_cli(argv, isolated_home)
    assert result.returncode in ALLOWED_EXIT_CODES, (
        f"camdb {' '.join(argv)} exited {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def test_harness_catches_a_prompt(isolated_home: dict[str, str]) -> None:
    """The harness itself must fail a command that reads stdin."""
    import subprocess
    import sys

    from tests.cli_harness import _close_stdin

    proc = subprocess.run(
        [sys.executable, "-c", "input('name? ')"],
        env=isolated_home,
        capture_output=True,
        text=True,
        preexec_fn=_close_stdin,
        check=False,
    )
    assert proc.returncode not in ALLOWED_EXIT_CODES


def test_version_json_shape(isolated_home: dict[str, str]) -> None:
    result = run_cli(["version", "--json"], isolated_home)
    assert result.returncode == 0
    assert set(json.loads(result.stdout)) == {"camdb", "sqlite"}
