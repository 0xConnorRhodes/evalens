"""Every layer package imports cleanly and the placeholders behave."""

import importlib

import pytest

import evalens
from evalens.services import system
from evalens.web import create_app


@pytest.mark.parametrize(
    "module",
    [
        "evalens",
        "evalens.db",
        "evalens.services",
        "evalens.cli",
        "evalens.web",
        "evalens.agent",
        "evalens.platform",
    ],
)
def test_layer_imports(module: str) -> None:
    importlib.import_module(module)


def test_version_info() -> None:
    info = system.version_info()
    assert info.evalens == evalens.__version__
    assert info.sqlite.count(".") == 2


def test_web_healthz() -> None:
    client = create_app().test_client()
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ok"
