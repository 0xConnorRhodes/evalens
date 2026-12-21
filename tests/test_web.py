"""Web UI tests through the Flask test client."""

import io
from collections.abc import Iterator
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient

from evalens.services import cameras, datasheets, store
from evalens.web import SERVICE_OPERATIONS, create_app
from tests.conftest import write_csv
from tests.pdf_fixtures import make_pdf


@pytest.fixture
def web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Flask, Path]]:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    data = tmp_path / "data"
    app = create_app(data_dir=data, datasheets_dir=data / "datasheets")
    app.config["TESTING"] = True
    yield app, data


@pytest.fixture
def client(web: tuple[Flask, Path]) -> FlaskClient:
    return web[0].test_client()


def seed_review(data: Path, *, verified: bool = True) -> tuple[int, int]:
    """Two cameras with pending agent changes sharing one datasheet."""
    conn = store.open_store(store.db_path(data))
    try:
        body = make_pdf(["page one text", "page two text"])
        ds = datasheets.record_manual(conn, body, data / "datasheets", "Axis")
        ids = []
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
                },
                "agent",
                evidence={
                    name: cameras.Evidence(
                        source_quote="4 MP outdoor camera", source_page=2, quote_verified=verified
                    )
                    for name in (
                        "datasheet",
                        "resolution_mp",
                        "environment",
                        "channel_count",
                        "channel_status",
                    )
                },
            )
            ids.append(cam.id)
        return ids[0], ids[1]
    finally:
        conn.close()


def test_healthz_shape(client: FlaskClient) -> None:
    data = client.get("/healthz").get_json()
    assert data["status"] == "ok"
    assert "evalens" in data and data["db"].endswith("evalens.db")


def test_host_header_rejected(client: FlaskClient) -> None:
    assert client.get("/", headers={"Host": "evil.example.com"}).status_code == 403


def test_cross_site_origin_rejected(client: FlaskClient) -> None:
    resp = client.post("/research/stop", headers={"Origin": "https://evil.example.com"})
    assert resp.status_code == 403
    resp = client.post("/research/stop", headers={"Sec-Fetch-Site": "cross-site"})
    assert resp.status_code == 403


def test_parity_every_service_operation_has_a_route(web: tuple[Flask, Path]) -> None:
    app, _ = web
    rules = {(r.rule, m) for r in app.url_map.iter_rules() for m in r.methods or set()}
    missing = [
        f"{name}: {method} {path}"
        for name, (method, path) in SERVICE_OPERATIONS.items()
        if (path, method) not in rules
    ]
    assert not missing, f"missing routes: {missing}"


def test_home_import_counts(client: FlaskClient, tmp_path: Path) -> None:
    sheet = write_csv(
        tmp_path / "sheet.csv", [["Manufacturer", "Model"], ["Axis", "P1"], ["Axis", "P2"]]
    )
    with sheet.open("rb") as fh:
        resp = client.post(
            "/", data={"file": (fh, "sheet.csv")}, content_type="multipart/form-data"
        )
    assert resp.status_code == 200
    text = resp.get_data(as_text=True)
    assert 'id="new-count">2<' in text
    assert 'id="pending-count">2<' in text
    assert 'id="next-action"' in text
    with sheet.open("rb") as fh:
        resp = client.post(
            "/", data={"file": (fh, "sheet.csv")}, content_type="multipart/form-data"
        )
    assert 'id="matched-count">2<' in resp.get_data(as_text=True)


def test_camera_crud_and_filter(client: FlaskClient) -> None:
    resp = client.post(
        "/cameras/new",
        data={"manufacturer": "Axis", "model": "P1", "field_resolution_mp": "4"},
    )
    assert resp.status_code == 302
    page = client.get("/cameras").get_data(as_text=True)
    assert "P1" in page
    filtered = client.get("/cameras?field=resolution_mp&op=>=&value=4").get_data(as_text=True)
    assert "P1" in filtered
    empty = client.get("/cameras?field=resolution_mp&op=>&value=9").get_data(as_text=True)
    assert "No cameras match" in empty
    detail = client.get("/cameras/1")
    assert detail.status_code == 200 and "Axis" in detail.get_data(as_text=True)
    assert client.post("/cameras/1/edit", data={"field_environment": "outdoor"}).status_code == 302
    assert "outdoor" in client.get("/cameras/1").get_data(as_text=True)
    history = client.get("/cameras/1/history").get_data(as_text=True)
    assert "environment" in history
    assert client.post("/cameras/1/delete", data={}).status_code == 400
    assert client.post("/cameras/1/delete", data={"confirm": "on"}).status_code == 302
    client.get("/cameras")  # consume the flash message
    assert "P1" not in client.get("/cameras").get_data(as_text=True)


def test_manufacturers_flow(client: FlaskClient) -> None:
    assert (
        client.post(
            "/manufacturers/add", data={"name": "WebMfr", "kind": "third_party"}
        ).status_code
        == 302
    )
    assert (
        client.post("/manufacturers/alias", data={"name": "WebMfr", "alias": "WMFR"}).status_code
        == 302
    )
    assert client.post("/manufacturers/add", data={"name": "Other"}).status_code == 302
    resp = client.post(
        "/manufacturers/merge", data={"source": "Other", "target": "WebMfr", "confirm": "on"}
    )
    assert resp.status_code == 302
    assert "WebMfr" in client.get("/manufacturers").get_data(as_text=True)


def test_review_page_shows_evidence_and_pdf(client: FlaskClient, web: tuple[Flask, Path]) -> None:
    first, _ = seed_review(web[1])
    page = client.get(f"/review/{first}")
    text = page.get_data(as_text=True)
    assert page.status_code == 200
    assert "1 of 2" in text
    assert "4 MP outdoor camera" in text
    assert "page 2" in text
    assert "datasheet-viewer" in text and "ds-page-img" in text and "iframe" not in text
    pdf = client.get("/datasheets/1")
    assert pdf.status_code == 200 and pdf.mimetype == "application/pdf"


def test_review_unverified_quote_flagged(client: FlaskClient, web: tuple[Flask, Path]) -> None:
    first, _ = seed_review(web[1], verified=False)
    text = client.get(f"/review/{first}").get_data(as_text=True)
    assert "unverified-flag" in text and "unverified quote" in text


def test_review_approve_advances_and_undo(client: FlaskClient, web: tuple[Flask, Path]) -> None:
    first, second = seed_review(web[1])
    resp = client.post(f"/review/{first}/approve", headers={"HX-Request": "true"})
    assert resp.status_code == 200
    assert resp.headers.get("HX-Push-Url", "").endswith(f"/review/{second}")
    assert f'data-camera-id="{second}"' in resp.get_data(as_text=True)
    client.get("/review")  # consume the flash message
    listing = client.get("/review").get_data(as_text=True)
    assert "P1" not in listing and "P2" in listing
    assert client.post("/review/undo").status_code == 302
    assert "P1" in client.get("/review").get_data(as_text=True)


def test_review_edit_reject_verify(client: FlaskClient, web: tuple[Flask, Path]) -> None:
    first, _ = seed_review(web[1])
    assert (
        client.post(
            f"/review/{first}/edit", data={"field": "environment", "value": "indoor"}
        ).status_code
        == 302
    )
    conn = store.open_store(store.db_path(web[1]))
    try:
        changes = cameras.history(conn, first)
        env = [c for c in changes if c.field == "environment" and c.actor == "human"]
        assert env and env[-1].new == "indoor"
        res_change = next(c for c in changes if c.field == "resolution_mp" and not c.reviewed_at)
    finally:
        conn.close()
    assert (
        client.post(f"/review/{first}/reject", data={"change": str(res_change.id)}).status_code
        == 302
    )
    assert client.post(f"/review/{first}/verify-channels").status_code == 302


def test_failed_research_review_actions(client: FlaskClient, web: tuple[Flask, Path]) -> None:
    conn = store.open_store(store.db_path(web[1]))
    try:
        cam = cameras.add(conn, "Axis", "F1", {})
        conn.execute(
            "INSERT INTO research_failure (camera_id, note, run_id, failed_at)"
            " VALUES (?, ?, NULL, ?)",
            (cam.id, "no datasheet found", "2026-11-30T00:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()
    text = client.get(f"/review/{cam.id}").get_data(as_text=True)
    assert "no datasheet found" in text
    body = make_pdf(["manual sheet"])
    resp = client.post(
        f"/review/{cam.id}/datasheet-upload",
        data={"file": (io.BytesIO(body), "sheet.pdf")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 302
    conn = store.open_store(store.db_path(web[1]))
    try:
        assert cameras.show(conn, cam.id).fields.get("datasheet") is not None
    finally:
        conn.close()
    assert client.post(f"/review/{cam.id}/approve").status_code == 302


def test_research_pages_and_spawn(client: FlaskClient, web: tuple[Flask, Path]) -> None:
    app, _data = web
    spawned: list[list[str]] = []
    app.config["EVALENS_SPAWNER"] = spawned.append
    assert (
        client.post("/cameras/new", data={"manufacturer": "Axis", "model": "P1"}).status_code == 302
    )
    assert client.post("/research/request", data={"camera_id": "1"}).status_code == 302
    page = client.get("/research").get_data(as_text=True)
    assert "P1" in page
    fragment = client.get("/research/fragment")
    assert fragment.status_code == 200
    assert client.post("/research/run", data={"limit": "2"}).status_code == 302
    assert spawned and spawned[0][:2] == ["research", "run"]
    assert client.post("/research/stop").status_code == 302
    assert client.post("/research/clear", data={}).status_code == 302


def test_reports_download(
    client: FlaskClient, web: tuple[Flask, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tests.conftest as conftest

    fixture = Path(conftest.__file__).parent / "fixtures" / "hcl_page.html"
    monkeypatch.setenv("EVALENS_HCL_URL", fixture.as_uri())
    # The app was already created; reports read settings captured at creation,
    # so rebuild with the env in place.
    app = create_app(data_dir=web[1], datasheets_dir=web[1] / "datasheets")
    c = app.test_client()
    sheet = write_csv(tmp_path / "inv.csv", [["Manufacturer", "Model"], ["Axis", "P1"]])
    with sheet.open("rb") as fh:
        resp = c.post(
            "/reports/equivalents",
            data={"file": (fh, "inv.csv"), "no_msrp": "on"},
            content_type="multipart/form-data",
        )
    assert resp.status_code == 200
    assert resp.mimetype == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_config_db_doctor_pages(client: FlaskClient) -> None:
    assert "data_dir" in client.get("/config").get_data(as_text=True)
    assert client.post("/db/backup").status_code == 302
    db_page = client.get("/db").get_data(as_text=True)
    assert "evalens.db" in db_page
    assert client.get("/doctor").status_code == 200
    assert client.get("/hcl").status_code == 200
    assert client.get("/export").status_code == 200


def test_error_page_shows_raw_error(client: FlaskClient) -> None:
    resp = client.get("/cameras/999")
    assert resp.status_code == 404
    text = resp.get_data(as_text=True)
    assert "Raw error" in text and "Copy error" in text


def test_no_external_assets(client: FlaskClient) -> None:
    import re

    for url in ("/", "/review", "/research", "/reports"):
        text = client.get(url).get_data(as_text=True)
        externals = [
            m for m in re.findall(r'(?:src|href)="(https?://[^"]+)"', text) if "127.0.0.1" not in m
        ]
        assert not externals, (url, externals)


def test_review_pane_transitions_both_ways(client: FlaskClient, web: tuple[Flask, Path]) -> None:
    first, _second = seed_review(web[1])
    with_datasheet = client.get(f"/review/{first}").get_data(as_text=True)
    assert 'id="datasheet-viewer" class=""' in with_datasheet
    assert 'id="ds-none" class="d-none"' in with_datasheet
    conn = store.open_store(store.db_path(web[1]))
    try:
        bare = cameras.add(conn, "Axis", "P3", {})
        conn.execute(
            "INSERT INTO research_failure (camera_id, note, run_id, failed_at)"
            " VALUES (?, ?, NULL, ?)",
            (bare.id, "no datasheet found", "2026-11-30T00:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()
    without = client.get(f"/review/{bare.id}").get_data(as_text=True)
    assert 'id="datasheet-viewer" class="d-none"' in without
    assert 'id="ds-none" class=""' in without
    js = client.get("/static/evalens.js").get_data(as_text=True)
    assert "getElementById('ds-none')" in js
    assert "v.classList.add('d-none')" in js
    assert "v.classList.remove('d-none')" in js
    assert "none.classList.remove('d-none')" in js
    assert "none.classList.add('d-none')" in js
