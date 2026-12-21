"""AST guards for rules ruff cannot scope per package."""

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "evalens"


def _py_files(sub: str = "") -> list[Path]:
    return sorted((SRC / sub).rglob("*.py"))


def _calls(tree: ast.AST) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            yield ast.unparse(node.func)


def _attrs(tree: ast.AST) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            yield ast.unparse(node)


@pytest.mark.parametrize("path", _py_files(), ids=lambda p: str(p.relative_to(SRC)))
def test_input_only_for_spec_confirmation(path: Path) -> None:
    """input() lives only in cli/spec_select.py (the yes/no confirmation)."""
    calls = set(_calls(ast.parse(path.read_text())))
    assert not calls & {"getpass.getpass", "getpass"}
    if path != SRC / "cli" / "spec_select.py":
        assert not calls & {"input", "builtins.input"}


@pytest.mark.parametrize("path", _py_files("services"), ids=lambda p: p.name)
def test_services_do_not_print_exit_or_read_env(path: Path) -> None:
    tree = ast.parse(path.read_text())
    calls = set(_calls(tree))
    attrs = set(_attrs(tree))
    assert not calls & {"print", "exit", "quit", "sys.exit", "os.getenv", "os.system"}
    assert not attrs & {"os.environ", "sys.stdin", "sys.stdout", "sys.stderr"}


def test_tree_is_nonempty() -> None:
    assert _py_files("services")
