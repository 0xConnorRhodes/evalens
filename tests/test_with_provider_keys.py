"""scripts/bin/with-provider-keys: decrypted keys reach the command's
environment only, an existing export wins, and nothing is printed.

A fake ``sops`` on PATH stands in for decryption, so the test needs no
age key.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "bin" / "with-provider-keys"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None, reason="bash script"
)


def fake_sops(tmp_path: Path, *, fail: bool = False) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sops = bin_dir / "sops"
    body = (
        "exit 1"
        if fail
        else 'echo "EXA_API_KEY=exa-from-sops"; echo "PARALLEL_API_KEY=par-from-sops";'
        ' echo "OTHER=ignored"'
    )
    sops.write_text(f'#!/usr/bin/env bash\n[ "$1" = --decrypt ] || exit 9\n{body}\n')
    sops.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in ("EXA_API_KEY", "PARALLEL_API_KEY")}
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    return env


def run(env: dict[str, str], *cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT), *cmd], env=env, capture_output=True, text=True, timeout=30, check=False
    )


def test_keys_reach_the_command_and_nothing_else(tmp_path: Path) -> None:
    env = fake_sops(tmp_path)
    probe = 'printf "%s|%s|%s" "$EXA_API_KEY" "$PARALLEL_API_KEY" "${OTHER:-unset}"'
    result = run(env, "bash", "-c", probe)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "exa-from-sops|par-from-sops|unset"
    assert result.stderr == ""


def test_an_existing_export_wins(tmp_path: Path) -> None:
    env = fake_sops(tmp_path)
    env["EXA_API_KEY"] = "already-set"
    result = run(env, "bash", "-c", 'printf "%s" "$EXA_API_KEY"')
    assert result.stdout == "already-set"


def test_failures_exit_nonzero_without_running_the_command(tmp_path: Path) -> None:
    env = fake_sops(tmp_path, fail=True)
    result = run(env, "bash", "-c", "echo ran")
    assert result.returncode == 1 and "ran" not in result.stdout
    assert run(env).returncode == 2


def test_the_committed_secrets_file_is_encrypted() -> None:
    text = (ROOT / "secrets.yaml").read_text()
    data = [ln for ln in text.splitlines() if ln and not ln.startswith((" ", "sops:"))]
    assert {ln.split(":", 1)[0] for ln in data} == {
        "EXA_API_KEY",
        "PARALLEL_API_KEY",
        "ARIZE_API_KEY",
        "ARIZE_SPACE_ID",
        "ARIZE_OTLP_ENDPOINT",
        "ARIZE_PROJECT_NAME",
    }
    assert all(ln.split(":", 1)[1].strip().startswith("ENC[AES256_GCM,") for ln in data)
