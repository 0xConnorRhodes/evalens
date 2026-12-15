"""`evalens serve` and bare `evalens review` reach the web server entry point.

Both are foreground servers, so the tests patch the child-process call the
CLI makes (`python -m evalens.web`) and assert the argv instead of serving.
"""

import subprocess

import pytest

from tests.conftest import CliRun


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_call(argv: list[str]) -> int:
        calls.append(argv)
        return 0

    monkeypatch.setattr(subprocess, "call", fake_call)
    return calls


def test_serve_launches_web_process_at_root(cli: CliRun, spawned: list[list[str]]) -> None:
    result = cli("serve", "--no-open", "--port", "8799")
    assert result.exit_code == 0, result.stdout + result.stderr
    assert len(spawned) == 1
    argv = spawned[0]
    assert argv[1:3] == ["-m", "evalens.web"]
    assert argv[argv.index("--start-path") + 1] == "/"
    assert argv[argv.index("--port") + 1] == "8799"
    assert "--no-open" in argv


def test_bare_review_launches_web_process_at_review_queue(
    cli: CliRun, spawned: list[list[str]]
) -> None:
    result = cli("review")
    assert result.exit_code == 0, result.stdout + result.stderr
    assert len(spawned) == 1
    argv = spawned[0]
    assert argv[1:3] == ["-m", "evalens.web"]
    assert argv[argv.index("--start-path") + 1] == "/review"
    assert "--no-open" not in argv


def test_bare_review_respects_no_open_and_port(cli: CliRun, spawned: list[list[str]]) -> None:
    result = cli("review", "--no-open", "--port", "8801")
    assert result.exit_code == 0, result.stdout + result.stderr
    argv = spawned[0]
    assert argv[argv.index("--port") + 1] == "8801"
    assert "--no-open" in argv


def test_review_subcommands_do_not_launch_the_server(cli: CliRun, spawned: list[list[str]]) -> None:
    result = cli("review", "list")
    assert result.exit_code == 0, result.stdout + result.stderr
    assert spawned == []
