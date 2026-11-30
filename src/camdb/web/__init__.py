"""Local Flask web UI. Imports only camdb.services."""

from flask import Flask

from camdb.services import system


def create_app() -> Flask:
    app = Flask(__name__)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        info = system.version_info()
        return {"status": "ok", "camdb": info.camdb}

    return app
