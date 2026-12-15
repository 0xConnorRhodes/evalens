"""A small synthetic camera world shared by the report tests."""

import sqlite3
from pathlib import Path

from evalens.services import cameras, hcl, reports
from tests.conftest import HCL_FIXTURE, HCL_URL, write_csv

SPEC = ["form_factor", "resolution_mp"]

THIRD_PARTY: dict[tuple[str, str], dict[str, object]] = {
    # HCL-listed (the fixture page lists P3245-LVE and QNV-8080R)
    ("Axis", "P3245-LVE"): {
        "resolution_mp": 2,
        "form_factor": "dome",
        "environment": "outdoor",
        "channel_count": 1,
        "channel_status": "inferred",
        "onvif_status": "supported",
        "onvif_profiles": ["S", "T"],
    },
    ("Hanwha", "QNV-8080R"): {
        "resolution_mp": 5,
        "form_factor": "dome",
        "environment": "outdoor",
        "channel_count": 1,
        "channel_status": "inferred",
    },
    ("Axis", "P3727-PLE"): {
        "resolution_mp": 8,
        "form_factor": "multisensor",
        "environment": "outdoor",
        "channel_count": 4,
        "channel_status": "inferred",
        "onvif_status": "supported",
        "onvif_profiles": ["S"],
    },
    ("Hikvision", "DS-1"): {
        "resolution_mp": 4,
        "form_factor": "bullet",
        "environment": "outdoor",
        "channel_count": 1,
        "channel_status": "inferred",
        "onvif_status": "unspecified",
    },
    ("Bosch", "VIP-X16"): {
        "resolution_mp": 2,
        "form_factor": "encoder",
        "channel_count": 16,
        "channel_status": "inferred",
        "onvif_status": "supported",
        "onvif_profiles": ["G"],
        "rtsp": True,
    },
    ("Sony", "SPK-1"): {
        "form_factor": "speaker",
        "resolution_mp": 1,
        "channel_count": 1,
        "channel_status": "inferred",
        "onvif_status": "unsupported",
    },
    ("Vivotek", "FD9-V"): {
        "resolution_mp": 5,
        "form_factor": "dome",
        "environment": "indoor",
        "varifocal": True,
        "channel_count": 1,
        "channel_status": "inferred",
        "onvif_status": "unsupported",
    },
}

VERKADA: dict[str, dict[str, object]] = {
    "CD43": {"form_factor": "dome", "resolution_mp": 5, "environment": "indoor"},
    "CD53": {"form_factor": "dome", "resolution_mp": 5, "environment": "indoor", "varifocal": True},
    "CD53-E": {
        "form_factor": "dome",
        "resolution_mp": 5,
        "environment": "outdoor",
        "varifocal": True,
        "msrp_usd": 1299,
    },
    "CD63-E": {"form_factor": "dome", "resolution_mp": 8, "environment": "outdoor"},
    "CB53-E": {"form_factor": "bullet", "resolution_mp": 5, "environment": "outdoor"},
    "CH63-E": {
        "form_factor": "multisensor",
        "resolution_mp": 8,
        "environment": "outdoor",
        "channel_count": 4,
        "channel_status": "inferred",
    },
    "CD32-E": {"form_factor": "dome", "resolution_mp": 3, "environment": "outdoor"},
}

INVENTORY = [
    ["Name", "Manufacturer", "Model", "Qty"],
    ["Lobby", "Axis", "P3245-LVE", "2"],
    ["Dock", "Hanwha", "QNV-8080R", "1"],
    ["Roof", "Axis", "P3727-PLE", "1"],
    ["Gate", "Hikvision", "DS-1", "3"],
    ["Rack", "Bosch", "VIP-X16", "1"],
    ["Hall", "Axis Communications", "P3245-LVE", "1"],
    ["Paging", "Sony", "SPK-1", "1"],
    ["Office", "Vivotek", "FD9-V", "1"],
    ["Yard", "Acme Optics", "AO-9", "2"],
    ["Spare", "", "", "4"],
    ["Typo", "Axsi", "Q1", "1"],
]


def populate(conn: sqlite3.Connection, *, sync: bool = True) -> None:
    for (mfr, model), values in THIRD_PARTY.items():
        cameras.add(conn, mfr, model, values)
    for model, values in VERKADA.items():
        cameras.add(conn, "Verkada", model, {"latest": True, **values})
    cameras.add(
        conn, "Verkada", "CD52-E", {"form_factor": "dome", "resolution_mp": 5, "latest": False}
    )
    conn.execute("UPDATE camera SET no_equivalent = 1 WHERE model = 'CD32-E'")
    if sync:
        hcl.sync(conn, HCL_URL, lambda url: HCL_FIXTURE.read_text())


def inventory(tmp_path: Path, rows: list[list[str]] | None = None) -> Path:
    return write_csv(tmp_path / "site.csv", rows or INVENTORY)


def report(
    conn: sqlite3.Connection, tmp_path: Path, kind: reports.Kind, **kw: object
) -> reports.ReportResult:
    src = kw.pop("input", None) or inventory(tmp_path)
    req = reports.ReportRequest(
        kind=kind,
        input=src,  # type: ignore[arg-type]
        output=tmp_path / f"out.{kind}.xlsx",
        spec=SPEC,
        **kw,  # type: ignore[arg-type]
    )
    return reports.run(conn, reports.prepare(req))
