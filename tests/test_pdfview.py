from pathlib import Path

import pytest

from evalens.services import datasheets, pdfview, store
from evalens.web import create_app
from tests.pdf_fixtures import make_pdf


def _pdf(tmp_path: Path) -> Path:
    path = tmp_path / "sheet.pdf"
    path.write_bytes(
        make_pdf(
            [
                "Sensor 1/2.8 inch CMOS",
                "Max resolution 1920 x 1080 at 30 fps",
            ]
        )
    )
    return path


def test_exact_match(tmp_path):
    rects = pdfview.find_quote_rects(_pdf(tmp_path), 1, "1/2.8 inch CMOS")
    assert len(rects) == 1
    assert 0 < rects[0].x < 1 and 0 < rects[0].y < 1


def test_whitespace_and_punctuation_drift(tmp_path):
    rects = pdfview.find_quote_rects(_pdf(tmp_path), 2, "Max  resolution: 1920x1080, at 30 fps")
    assert rects


def test_not_found(tmp_path):
    assert pdfview.find_quote_rects(_pdf(tmp_path), 1, "thermal imaging range") == []


def test_render_png(tmp_path):
    png = pdfview.render_page_png(_pdf(tmp_path), 1)
    assert png.startswith(b"\x89PNG")
    assert pdfview.page_count(_pdf(tmp_path)) == 2


def test_page_and_highlight_routes(web, client):
    _app, data = web
    conn = store.open_store(store.db_path(data))
    try:
        ds = datasheets.record_manual(
            conn, make_pdf(["Sensor 1/2.8 inch CMOS"]), data / "datasheets", "Acme"
        )
    finally:
        conn.close()
    page = client.get(f"/datasheets/{ds.id}/page/1")
    assert page.status_code == 200
    assert page.mimetype == "image/png"
    assert client.get(f"/datasheets/{ds.id}/page/9").status_code == 404
    hit = client.get(
        f"/datasheets/{ds.id}/highlight", query_string={"page": 1, "quote": "1/2.8 inch"}
    ).get_json()
    assert hit["found"] and hit["rects"] and hit["page_count"] == 1
    miss = client.get(
        f"/datasheets/{ds.id}/highlight", query_string={"page": 1, "quote": "thermal range"}
    ).get_json()
    assert miss["found"] is False and miss["rects"] == []


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    data = tmp_path / "data"
    app = create_app(data_dir=data, datasheets_dir=data / "datasheets")
    app.config["TESTING"] = True
    return app, data


@pytest.fixture
def client(web):
    return web[0].test_client()


def test_multi_line_quote(tmp_path):
    path = tmp_path / "sheet.pdf"
    path.write_bytes(
        make_pdf(["Sensor 1/2.8 inch CMOS\nMax resolution 1920 x 1080"])
    )
    rects = pdfview.find_quote_rects(
        path, 1, "1/2.8 inch CMOS Max resolution 1920 x 1080"
    )
    assert len(rects) == 2
    assert rects[0].y < rects[1].y
