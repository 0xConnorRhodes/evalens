"""Spreadsheet import: column detection, cleaning, manufacturer handling, flags, idempotence."""

import sqlite3
from pathlib import Path

import pytest

from evalens.services import cameras, importer, manufacturers, research
from evalens.services.errors import UsageError
from tests.conftest import dump_tables, write_csv, write_xlsx

SPEC = ["form_factor", "resolution_mp"]


def _import(conn: sqlite3.Connection, *files: Path, **kw: object) -> importer.ImportResult:
    req = importer.ImportRequest(files=list(files), spec=kw.pop("spec", SPEC), **kw)  # type: ignore[arg-type]
    return importer.run(conn, req)


def _cams(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return [(r.manufacturer, r.model) for r in cameras.list_cameras(conn, cameras.ListQuery())]


@pytest.fixture
def sheet(tmp_path: Path) -> Path:
    return write_csv(
        tmp_path / "site.csv",
        [
            ["Name", "Manufacturer", "Model", "IP"],
            ["Lobby", "Axis", "P3245-LVE", "10.0.0.1"],
            ["Dock", "Axis Communications", "axis p3245-lve", "10.0.0.2"],
            ["Gate", "Hanwha", "XNV-8080R Network Camera", "10.0.0.3"],
            ["Hall", "Hanwha", "XNV-8080R", "10.0.0.4"],
            ["Roof", "Acme Optics", "AO-1 (CH1)", "10.0.0.5"],
            ["Spare", "", "", ""],
            ["", "", "", ""],
        ],
    )


def test_adds_new_cameras_and_flags_them(conn: sqlite3.Connection, sheet: Path) -> None:
    result = _import(conn, sheet)
    assert _cams(conn) == [("Acme Optics", "AO-1"), ("Axis", "P3245-LVE"), ("Hanwha", "XNV-8080R")]
    assert result.manufacturers_created == ["Acme Optics"]
    assert len(result.added) == 3
    assert result.rows == 5
    assert result.blank_rows == 1
    assert result.requests_added == 6
    assert [e.fields for e in research.queue(conn)] == [SPEC, SPEC, SPEC]
    assert {c.status for c in cameras.list_cameras(conn, cameras.ListQuery())} == {"research"}


def test_second_import_changes_nothing(conn: sqlite3.Connection, sheet: Path) -> None:
    _import(conn, sheet)
    before = dump_tables(conn)
    again = _import(conn, sheet)
    assert dump_tables(conn) == before
    assert not again.changed
    assert again.added == [] and again.flagged == [] and again.manufacturers_created == []


def test_dry_run_changes_nothing(conn: sqlite3.Connection, sheet: Path) -> None:
    before = dump_tables(conn)
    result = _import(conn, sheet, dry_run=True)
    assert dump_tables(conn) == before
    assert len(result.added) == 3 and result.manufacturers_created == ["Acme Optics"]


def test_no_research_adds_without_flags(conn: sqlite3.Connection, sheet: Path) -> None:
    result = _import(conn, sheet, research=False)
    assert len(result.added) == 3 and result.requests_added == 0
    assert research.queue(conn) == []
    assert {c.status for c in cameras.list_cameras(conn, cameras.ListQuery())} == {"new"}


def test_existing_cameras_flagged_only_for_missing_fields(
    conn: sqlite3.Connection, sheet: Path
) -> None:
    cameras.add(conn, "Axis", "P3245-LVE", {"form_factor": "dome", "resolution_mp": 2})
    cameras.add(conn, "Hanwha", "XNV-8080R", {"form_factor": "dome"})
    result = _import(conn, sheet)
    by_model = {c.model: c for c in result.cameras}
    assert by_model["P3245-LVE"].added is False and by_model["P3245-LVE"].flagged == []
    assert by_model["XNV-8080R"].added is False and by_model["XNV-8080R"].flagged == [
        "resolution_mp"
    ]
    assert by_model["AO-1"].added is True
    assert cameras.resolve(conn, "Axis", "P3245-LVE").status == "new"


def test_spec_option(conn: sqlite3.Connection, sheet: Path) -> None:
    _import(conn, sheet, spec=["environment"])
    assert {tuple(e.fields) for e in research.queue(conn)} == {("environment",)}
    with pytest.raises(UsageError, match="not a researchable field"):
        _import(conn, sheet, spec=["colour"])


def test_near_match_manufacturer_skips_row_with_suggestion(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    f = write_csv(
        tmp_path / "t.csv",
        [["Manufacturer", "Model"], ["Hikvisoin", "DS-2CD2143"], ["Hikvision", "DS-2CD2387"]],
    )
    result = _import(conn, f)
    assert [(n.row, n.value, n.suggestion) for n in result.near_matches] == [
        (2, "Hikvisoin", "Hikvision")
    ]
    assert _cams(conn) == [("Hikvision", "DS-2CD2387")]
    assert manufacturers.resolve(conn, "Hikvisoin") is None


def test_unknown_manufacturer_created_once(conn: sqlite3.Connection, tmp_path: Path) -> None:
    f = write_csv(
        tmp_path / "t.csv",
        [
            ["Make", "Model Number"],
            ["Zenith Cam", "Z1"],
            ["zenith cam", "Z2"],
            ["ZENITH  CAM", "Z1"],
        ],
    )
    result = _import(conn, f)
    assert result.manufacturers_created == ["Zenith Cam"]
    assert _cams(conn) == [("Zenith Cam", "Z1"), ("Zenith Cam", "Z2")]


def test_combined_column(conn: sqlite3.Connection, tmp_path: Path) -> None:
    f = write_csv(
        tmp_path / "t.csv",
        [
            ["Camera Model"],
            ["Axis Communications P3245-LVE Dome Camera"],
            ["Panasonic / i-PRO WV-S2136"],
            ["Zenith Z9 PTZ Camera"],
            ["Axis"],
            ["Hanwha Default"],
        ],
    )
    result = _import(conn, f)
    assert _cams(conn) == [("Axis", "P3245-LVE"), ("Panasonic", "WV-S2136"), ("Zenith", "Z9")]
    assert [n.value for n in result.unmatched] == ["Axis"]
    assert [n.value for n in result.generic_skipped] == ["Default"]


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("P3245-LVE", "P3245-LVE"),
        ("P3245-LVE Network Camera", "P3245-LVE"),
        ("P3245-LVE network camera", "P3245-LVE"),
        ("P3245-LVE PTZ Camera", "P3245-LVE"),
        ("AO-1 (CH1)", "AO-1"),
        ("AO-1(CH1)", "AO-1"),
        ("AO-1 IR Network Camera", "AO-1"),
        ("XCamera", "XCamera"),
        ("IR", "IR"),
        ("Camera", "Camera"),
    ],
)
def test_strip_suffixes(raw: str, clean: str) -> None:
    assert importer.strip_suffixes(raw, importer.load_rules()) == clean


def test_generic_names_skipped(conn: sqlite3.Connection, tmp_path: Path) -> None:
    f = write_csv(
        tmp_path / "t.csv",
        [
            ["Manufacturer", "Model"],
            ["Axis", "Universal Driver"],
            ["Axis", "generic"],
            ["Axis", "M3106"],
        ],
    )
    result = _import(conn, f)
    assert sorted(n.value for n in result.generic_skipped) == ["Universal Driver", "generic"]
    assert _cams(conn) == [("Axis", "M3106")]


def test_xlsx_and_numeric_cells(conn: sqlite3.Connection, tmp_path: Path) -> None:
    f = write_xlsx(
        tmp_path / "t.xlsx",
        [[None], ["Vendor", "Model"], ["Sony", 6300.0], ["Sony", "SNC-VB770"]],
    )
    _import(conn, f)
    assert _cams(conn) == [("Sony", "6300"), ("Sony", "SNC-VB770")]


def test_explicit_columns_by_name_and_number(conn: sqlite3.Connection, tmp_path: Path) -> None:
    f = write_csv(tmp_path / "t.csv", [["Device", "Brand Name", "Part"], ["d1", "Axis", "M1"]])
    with pytest.raises(UsageError, match="cannot find the model column") as exc:
        _import(conn, f)
    assert exc.value.fix is not None and "--model-column" in exc.value.fix
    assert "import.model_column" in exc.value.fix
    _import(conn, f, manufacturer_column="brand name", model_column="3")
    assert _cams(conn) == [("Axis", "M1")]
    with pytest.raises(UsageError, match="no column named 'nope'"):
        _import(conn, f, model_column="nope")
    with pytest.raises(UsageError, match="out of range"):
        _import(conn, f, model_column="9")


def test_multiple_files_dedupe(conn: sqlite3.Connection, sheet: Path, tmp_path: Path) -> None:
    other = write_csv(tmp_path / "b.csv", [["Manufacturer", "Model"], ["Axis", "P3245-LVE"]])
    result = _import(conn, sheet, other)
    assert len(result.added) == 3


@pytest.mark.parametrize("rows", [[], [["Manufacturer", "Model"]], [[""], [""]]])
def test_empty_sheets(conn: sqlite3.Connection, tmp_path: Path, rows: list[list[str]]) -> None:
    result = _import(conn, write_csv(tmp_path / "e.csv", rows))
    assert result.cameras == [] and not result.changed


def test_bad_inputs(conn: sqlite3.Connection, tmp_path: Path) -> None:
    with pytest.raises(UsageError, match="no such file"):
        _import(conn, tmp_path / "missing.csv")
    bad = tmp_path / "x.txt"
    bad.write_text("hi")
    with pytest.raises(UsageError, match="unsupported file type"):
        _import(conn, bad)
    with pytest.raises(UsageError, match="no input files"):
        _import(conn)


def test_models_in_is_read_only(conn: sqlite3.Connection, sheet: Path) -> None:
    cameras.add(conn, "Axis", "P3245-LVE", {})
    before = dump_tables(conn)
    ids = importer.models_in(conn, [sheet], None, None)
    assert dump_tables(conn) == before
    assert ids == [cameras.resolve(conn, "Axis", "P3245-LVE").id]


def test_longest_manufacturer_prefix_wins(conn: sqlite3.Connection, tmp_path: Path) -> None:
    manufacturers.add(conn, "Axis Pro")
    f = write_csv(tmp_path / "t.csv", [["Model"], ["Axis Pro Q1"], ["Axis Q1"]])
    _import(conn, f)
    assert _cams(conn) == [("Axis", "Q1"), ("Axis Pro", "Q1")]
