"""Required spec: --spec parsing, the fzf menu, and confirmation."""

import subprocess
from types import SimpleNamespace

import pytest

from evalens.cli import spec_select
from evalens.services.errors import UsageError


def _tty(monkeypatch: pytest.MonkeyPatch, value: bool) -> None:
    monkeypatch.setattr(spec_select, "_is_tty", lambda: value)


def _fzf(monkeypatch: pytest.MonkeyPatch, stdout: str, returncode: int = 0) -> dict:
    seen: dict = {}

    def run(argv, **kwargs):  # type: ignore[no-untyped-def]
        seen["argv"] = argv
        seen["input"] = kwargs["input"]
        return SimpleNamespace(stdout=stdout, returncode=returncode)

    monkeypatch.setattr(spec_select.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(spec_select.subprocess, "run", run)
    return seen


def test_spec_all_excludes_datasheet() -> None:
    chosen = spec_select.expand_spec(["all"])
    assert chosen is not None
    assert "datasheet" not in chosen
    assert "rtsp" in chosen and "latest" in chosen
    assert len(chosen) == 15


def test_spec_unknown_lists_allowed() -> None:
    with pytest.raises(UsageError, match="not a researchable field"):
        spec_select.expand_spec(["colour"])


def test_menu_selection_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    _tty(monkeypatch, True)
    seen = _fzf(monkeypatch, "rtsp\tRTSP\nvarifocal\tVarifocal\n")
    chosen = spec_select.resolve_spec(
        None, defaults=["rtsp"], as_json=False, command="import"
    )
    assert chosen == ["rtsp", "varifocal"]
    assert "--multi" in seen["argv"]
    assert "rtsp\tRTSP (suggested)" in seen["input"]


@pytest.mark.parametrize("stdout,code", [("", 0), ("", 130), ("", 1)])
def test_menu_empty_or_esc_aborts(
    monkeypatch: pytest.MonkeyPatch, stdout: str, code: int
) -> None:
    _tty(monkeypatch, True)
    _fzf(monkeypatch, stdout, code)
    with pytest.raises(UsageError, match=r"aborted|no fields"):
        spec_select.resolve_spec(None, defaults=[], as_json=False, command="import")


def test_fzf_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _tty(monkeypatch, True)
    monkeypatch.setattr(spec_select.shutil, "which", lambda name: None)
    with pytest.raises(UsageError, match="fzf is not on PATH"):
        spec_select.resolve_spec(None, defaults=[], as_json=False, command="import")


@pytest.mark.parametrize("as_json", [False, True])
def test_non_tty_missing_spec_errors(
    monkeypatch: pytest.MonkeyPatch, as_json: bool
) -> None:
    _tty(monkeypatch, False)
    with pytest.raises(UsageError, match="needs --spec"):
        spec_select.resolve_spec(None, defaults=["rtsp"], as_json=as_json, command="import")


def test_explicit_spec_never_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    _tty(monkeypatch, False)
    assert spec_select.resolve_spec(
        ["rtsp"], defaults=[], as_json=False, command="import"
    ) == ["rtsp"]


def test_confirmation_yes_and_no(monkeypatch: pytest.MonkeyPatch) -> None:
    _tty(monkeypatch, True)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    spec_select.confirm(["summary"], yes=False, as_json=False)
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    with pytest.raises(UsageError, match="aborted"):
        spec_select.confirm(["summary"], yes=False, as_json=False)


def test_confirmation_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(prompt: str) -> str:
        raise AssertionError("prompted")

    monkeypatch.setattr("builtins.input", boom)
    _tty(monkeypatch, True)
    spec_select.confirm(["s"], yes=True, as_json=False)
    spec_select.confirm(["s"], yes=False, as_json=True)
    _tty(monkeypatch, False)
    spec_select.confirm(["s"], yes=False, as_json=False)


def test_subprocess_imported() -> None:
    assert subprocess is spec_select.subprocess
