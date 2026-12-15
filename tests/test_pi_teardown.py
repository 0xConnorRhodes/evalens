"""Pi runner teardown: a lingering child or grandchild must not hang a run.

Regression for the observed hang: a research run completed in the
database while the CLI process stayed alive, because the per-camera
Pi process (kept alive by the open-websearch MCP server it spawned)
never closed the driver's event stream, and the old blocking line
iteration had no working deadline once the stream went silent.
"""

import json
import os
import time
from pathlib import Path

import pytest

from evalens.agent import AgentTask
from evalens.agent.pi_runner import PiRunner

pytestmark = pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")

FAKE_PI = """
import json, os, subprocess, sys, time
pidfile = os.environ.get("FAKE_PI_PIDFILE", "")
gpidfile = os.environ.get("FAKE_PI_GPIDFILE", "")
child_code = (
    "import json, os, subprocess, time;"
    "g = subprocess.Popen(['sleep', '300']);"
    "open(os.environ['FAKE_PI_GPIDFILE'], 'w').write(json.dumps({'grandchild': g.pid}));"
    "time.sleep(300)"
)
child = subprocess.Popen([sys.executable, "-c", child_code])
# Do not settle, exit, or sleep until the grandchild exists and has
# recorded its pid, so the test never races the tree's own startup.
for _ in range(100):
    if gpidfile and os.path.exists(gpidfile):
        break
    time.sleep(0.05)
if pidfile:
    with open(pidfile, "w") as fh:
        json.dump({"pi": os.getpid(), "child": child.pid}, fh)
if os.environ.get("FAKE_PI_SETTLED"):
    print(json.dumps({"type": "agent_settled"}), flush=True)
if os.environ.get("FAKE_PI_EXIT"):
    raise SystemExit(0)  # leader dies at once; child and grandchild linger
time.sleep(300)
"""


class _StubTools:
    run_id = 7


def _write_fake_pi(tmp_path: Path) -> Path:
    fake = tmp_path / "fake-pi"
    fake.write_text("#!/usr/bin/env python3\n" + FAKE_PI, encoding="utf-8")
    fake.chmod(0o755)
    return fake


def _runner(tmp_path: Path, fake: Path, timeout_s: float) -> PiRunner:
    return PiRunner(
        "provider/model",
        db_path=tmp_path / "x.db",
        data_dir=tmp_path / "data",
        datasheets_dir=tmp_path / "ds",
        binary=str(fake),
        web_tools=[],
        timeout_s=timeout_s,
    )


def _assert_dead(pid: int) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        stat = Path(f"/proc/{pid}/stat")
        if stat.exists() and stat.read_text().split()[2] == "Z":
            return  # a zombie is dead; init reaps it on its own schedule
        time.sleep(0.1)
    raise AssertionError(f"process {pid} is still alive")


def _run_with_fake(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    settled: bool,
    timeout_s: float,
    exit_at_once: bool = False,
) -> tuple[float, object, dict[str, int]]:
    fake = _write_fake_pi(tmp_path)
    pidfile = tmp_path / "pids.json"
    gpidfile = tmp_path / "gpids.json"
    monkeypatch.setenv("FAKE_PI_PIDFILE", str(pidfile))
    monkeypatch.setenv("FAKE_PI_GPIDFILE", str(gpidfile))
    if settled:
        monkeypatch.setenv("FAKE_PI_SETTLED", "1")
    if exit_at_once:
        monkeypatch.setenv("FAKE_PI_EXIT", "1")
    runner = _runner(tmp_path, fake, timeout_s)
    task = AgentTask(1, "Axis", "P3717-PLE", [], "prompt")
    started = time.monotonic()
    result = runner.run(task, _StubTools())  # type: ignore[arg-type]
    elapsed = time.monotonic() - started
    pids = json.loads(pidfile.read_text(encoding="utf-8"))
    # The grandchild writes its pid just after spawning; it may land a
    # moment after the run returns, so wait briefly for the file.
    deadline = time.monotonic() + 5
    while not gpidfile.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    if gpidfile.exists():
        pids.update(json.loads(gpidfile.read_text(encoding="utf-8")))
    return elapsed, result, pids


def test_settled_run_kills_lingering_child_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elapsed, result, pids = _run_with_fake(tmp_path, monkeypatch, settled=True, timeout_s=60)
    assert elapsed < 20  # settled at once; teardown must not wait on the tree
    assert result.outcome == "failed"  # type: ignore[attr-defined]
    _assert_dead(pids["pi"])
    _assert_dead(pids["child"])
    _assert_dead(pids["grandchild"])


def test_silent_run_hits_deadline_and_kills_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elapsed, result, pids = _run_with_fake(tmp_path, monkeypatch, settled=False, timeout_s=2)
    assert elapsed < 20  # the deadline fires even when the stream goes silent
    assert "exceeded" in result.note  # type: ignore[attr-defined]
    _assert_dead(pids["pi"])
    _assert_dead(pids["child"])
    _assert_dead(pids["grandchild"])


def test_exited_leader_lingering_tree_is_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The leader exits at once while its child and grandchild keep the
    # output pipe open. The run must notice the leader is gone instead
    # of blocking on the stream, and teardown must still reach the
    # tree: the group outlives its reaped leader.
    elapsed, result, pids = _run_with_fake(
        tmp_path, monkeypatch, settled=False, timeout_s=60, exit_at_once=True
    )
    assert elapsed < 20
    assert result.outcome == "failed"  # type: ignore[attr-defined]
    _assert_dead(pids["child"])
    _assert_dead(pids["grandchild"])
