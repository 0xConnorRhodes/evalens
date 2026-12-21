"""Agent contract: every CLI command, run with stdin closed, succeeds or exits 2.

Only spec selection and its confirmation may prompt, and only on a TTY,
so stdin-closed runs must never hang or prompt.

The invocations run as real child processes (stdin closed, not empty) against
one shared, seeded data dir, concurrently, once per module; each parametrized
case then checks its own result.
"""

import csv
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.cli_harness import (
    ALLOWED_EXIT_CODES,
    SAMPLE_ROWS,
    SAMPLE_SHEET,
    SETUP,
    SMOKE_ARGS,
    CliResult,
    iter_command_paths,
    iter_invocations,
    run_cli,
    run_python,
)
from tests.conftest import isolated_env

INVOCATIONS = list(iter_invocations())


@pytest.fixture(scope="module")
def shared_env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    root = tmp_path_factory.mktemp("noprompt")
    env = isolated_env(root / "home")
    work = root / "work"
    work.mkdir()
    with (work / SAMPLE_SHEET).open("w", newline="") as fh:
        csv.writer(fh).writerows(SAMPLE_ROWS)
    env["EVALENS_TEST_CWD"] = str(work)
    for argv in SETUP:
        result = run_cli(argv, env, cwd=work)
        assert result.returncode == 0, result.stderr
    return env


@pytest.fixture(scope="module")
def results(shared_env: dict[str, str]) -> dict[tuple[str, ...], CliResult]:
    cwd = Path(shared_env["EVALENS_TEST_CWD"])
    workers = min(8, (os.cpu_count() or 2) * 2)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        done = pool.map(lambda argv: run_cli(argv, shared_env, cwd=cwd), INVOCATIONS)
        return dict(zip(INVOCATIONS, done, strict=True))


def test_harness_discovers_commands() -> None:
    paths = set(iter_command_paths())
    assert ("version",) in paths
    assert {("camera", "show"), ("research", "queue"), ("db", "check"), ("import",)} <= paths


def test_every_smoke_entry_names_a_real_command() -> None:
    assert set(SMOKE_ARGS) <= set(iter_command_paths())


@pytest.mark.parametrize("argv", INVOCATIONS, ids=lambda a: " ".join(a) or "<root>")
def test_command_with_stdin_closed(
    argv: tuple[str, ...], results: dict[tuple[str, ...], CliResult]
) -> None:
    result = results[argv]
    assert result.returncode in ALLOWED_EXIT_CODES, (
        f"evalens {' '.join(argv)} exited {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "Traceback" not in result.stderr


#: Smoke argv that deliberately stop at a usage check (a missing -y).
EXPECTED_USAGE_ERRORS = {
    ("camera", "undo", "Hanwha", "X1"),
    ("manufacturer", "merge", "Merge Me", "Axis"),
}


def test_smoke_args_do_real_work(results: dict[tuple[str, ...], CliResult]) -> None:
    """Argv with arguments must succeed, not just bounce off usage checks."""
    with_args = [(*path, *extra) for path, extras in SMOKE_ARGS.items() for extra in extras]
    codes = {a: results[a].returncode for a in with_args}
    assert {a for a, c in codes.items() if c != 0} == EXPECTED_USAGE_ERRORS
    assert {codes[a] for a in EXPECTED_USAGE_ERRORS} == {2}


def test_harness_catches_a_prompt(isolated_home: dict[str, str]) -> None:
    """The harness itself must fail a command that reads stdin."""
    result = run_python(["-c", "input('name? ')"], isolated_home)
    assert result.returncode not in ALLOWED_EXIT_CODES


def test_version_json_shape(results: dict[tuple[str, ...], CliResult]) -> None:
    result = results[("version", "--json")]
    assert result.returncode == 0
    assert set(json.loads(result.stdout)) == {"evalens", "sqlite"}
