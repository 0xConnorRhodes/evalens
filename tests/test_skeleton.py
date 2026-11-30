"""Every layer package imports cleanly and the placeholders behave."""

import importlib

import pytest

import camdb
from camdb.services import system
from camdb.web import create_app


@pytest.mark.parametrize(
    "module",
    [
        "camdb",
        "camdb.db",
        "camdb.services",
        "camdb.cli",
        "camdb.web",
        "camdb.agent",
        "camdb.platform",
    ],
)
def test_layer_imports(module: str) -> None:
    importlib.import_module(module)


def test_version_info() -> None:
    info = system.version_info()
    assert info.camdb == camdb.__version__
    assert info.sqlite.count(".") == 2


def test_web_healthz() -> None:
    client = create_app().test_client()
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ok"
