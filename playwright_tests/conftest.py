"""Playwright suite fixtures: a real server on an ephemeral port, seeded data."""

import os
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from tests.pdf_fixtures import make_pdf

from evalens.services import cameras, datasheets, store
from evalens.web import create_app


@pytest.fixture(scope="session")
def live_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("pw")
    os.environ["XDG_CONFIG_HOME"] = str(root / "config")
    data = root / "data"
    app = create_app(data_dir=data, datasheets_dir=data / "datasheets")
    conn = store.open_store(store.db_path(data))
    try:
        body = make_pdf(["page one text", "page two text"])
        ds = datasheets.record_manual(conn, body, data / "datasheets", "Axis")
        for model in ("P1", "P2"):
            cam = cameras.add(conn, "Axis", model, {})
            cameras.set_fields(
                conn,
                cam.id,
                {
                    "datasheet": ds.id,
                    "resolution_mp": 4,
                    "environment": "outdoor",
                    "channel_count": 2,
                    "channel_status": "inferred",
                    "form_factor": "dome",
                },
                "agent",
                evidence={
                    name: cameras.Evidence(
                        source_quote="4 MP outdoor camera", source_page=2, quote_verified=True
                    )
                    for name in ("resolution_mp", "environment")
                }
                | {
                    "form_factor": cameras.Evidence(
                        source_quote="dome camera", source_page=1, quote_verified=True
                    )
                },
            )
        run_id = conn.execute(
            "INSERT INTO research_run (status, started_at, heartbeat_at, model)"
            " VALUES ('running', '2026-11-30T00:00:00Z', '2026-11-30T00:00:00Z', 'fake')"
        ).lastrowid
        p1 = conn.execute("SELECT id FROM camera WHERE model = 'P1'").fetchone()[0]
        conn.execute(
            "INSERT INTO research_run_item (run_id, camera_id, state, activity)"
            " VALUES (?, ?, 'running', 'reading datasheet')",
            (run_id, p1),
        )
        conn.commit()
    finally:
        conn.close()
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    from waitress import serve

    thread = threading.Thread(target=lambda: serve(app, host="127.0.0.1", port=port), daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"


@pytest.fixture
def page() -> Iterator[object]:
    import shutil

    from playwright.sync_api import sync_playwright

    chrome = os.environ.get("EVALENS_PW_CHROME") or shutil.which("google-chrome")
    kwargs = {"executable_path": chrome} if chrome else {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(**kwargs)
        pg = browser.new_page()
        yield pg
        browser.close()
