"""Reports: row data and classification over the shared pipeline (styling is not asserted)."""

import sqlite3
from pathlib import Path

import openpyxl
import pytest

from evalens.services import cameras, reports, research
from evalens.services.classify import CcqValue
from evalens.services.classify import Compatibility as L
from evalens.services.errors import UsageError
from tests.conftest import CliRun, write_csv
from tests.report_fixtures import INVENTORY, inventory, populate, report


@pytest.fixture
def world(conn: sqlite3.Connection) -> sqlite3.Connection:
    populate(conn)
    return conn


def _models(rows: list[object]) -> list[tuple[str, str, int]]:
    return [(r.manufacturer, r.model, r.count) for r in rows]  # type: ignore[attr-defined]


COUNTED = [
    ("Axis", "P3245-LVE", 3),
    ("Hikvision", "DS-1", 3),
    ("Acme Optics", "AO-9", 2),
    ("Hanwha", "QNV-8080R", 1),
    ("Axis", "P3727-PLE", 1),
    ("Bosch", "VIP-X16", 1),
    ("Sony", "SPK-1", 1),
    ("Vivotek", "FD9-V", 1),
]


# ---------------------------------------------------------------- compatibility


def test_compatibility_rows_and_ladder(world: sqlite3.Connection, tmp_path: Path) -> None:
    r = report(world, tmp_path, "compatibility", count_column="Qty")
    rows = r.rows
    assert _models(rows) == [*COUNTED, ("", "BLANK", 4), ("Axsi", "Q1", 1)]
    assert [x.compatibility for x in rows] == [  # type: ignore[attr-defined]
        L.HCL,  # listed (the "Axis Communications" row folds into the same camera)
        L.ONVIF_UNSPECIFIED,
        L.NOT_COMPATIBLE,  # unknown model, imported implicitly
        L.HCL,
        L.ONVIF_S,
        L.RTSP,  # ONVIF without profile S falls through to RTSP
        L.NOT_COMPATIBLE,
        L.NOT_COMPATIBLE,
        L.NOT_COMPATIBLE,  # blank rows
        L.NOT_COMPATIBLE,  # unmatched (manufacturer typo)
    ]
    assert [x.research for x in rows][:3] == ["", "", "unresearched"]  # type: ignore[attr-defined]
    assert rows[0].resolution == 2 and rows[2].resolution == "NOT FOUND"  # type: ignore[attr-defined]
    assert r.unresearched == 1 and r.follow_up == "evalens research run"
    assert r.unmatched_rows == 1


def test_compatibility_summary(world: sqlite3.Connection, tmp_path: Path) -> None:
    r = report(world, tmp_path, "compatibility")  # counting rows
    sheet = r.sheets[0]
    col = len(reports.COMPAT_HEADERS) + 2
    summary = {sheet.get(i, col): sheet.get(i, col + 1) for i in range(1, 9)}
    assert summary == {
        "Total models": 10,
        "Total cameras": 11,
        "Known compatible models": 3,
        "Known compatible cameras": 4,
        "Requires onsite testing models": 2,
        "Requires onsite testing cameras": 2,
        "Not compatible models": 5,
        "Not compatible cameras": 5,
    }


def test_implicit_import_adds_and_flags_unknown_models(
    world: sqlite3.Connection, tmp_path: Path
) -> None:
    r = report(world, tmp_path, "compatibility")
    assert r.import_result is not None
    assert [(c.manufacturer, c.model) for c in r.import_result.added] == [("Acme Optics", "AO-9")]
    ref = cameras.resolve(world, "Acme Optics", "AO-9")
    assert ref.status == "research"
    assert {q.camera_id for q in research.queue(world)} == {ref.id}


# ---------------------------------------------------------------- ccq


def test_ccq_rows(world: sqlite3.Connection, tmp_path: Path) -> None:
    r = report(world, tmp_path, "ccq", count_column="Qty")
    rows = r.rows
    assert _models(rows) == [*COUNTED, ("Axsi", "Q1", 1), ("", "BLANK", 4)]
    assert [x.compatibility for x in rows] == [  # type: ignore[attr-defined]
        CcqValue.HCL,
        CcqValue.ONVIF_UNSPECIFIED,
        CcqValue.UNKNOWN,
        CcqValue.HCL,
        CcqValue.ONVIF_S,
        CcqValue.UNKNOWN,  # RTSP-only is Unknown on the form
        CcqValue.UNKNOWN,
        CcqValue.UNKNOWN,
        CcqValue.UNKNOWN,
        CcqValue.UNKNOWN,
    ]
    assert rows[2].notes == "unresearched"  # type: ignore[attr-defined]
    assert {x.firmware for x in rows} == {""}  # type: ignore[attr-defined]


def test_ccq_notes_link_the_datasheet(world: sqlite3.Connection, tmp_path: Path) -> None:
    world.execute(
        "INSERT INTO datasheet (id, url, fetched_via) VALUES (7, 'https://x/ds.pdf', 'direct')"
    )
    world.execute("UPDATE camera SET datasheet_id = 7 WHERE model = 'DS-1'")
    r = report(world, tmp_path, "ccq")
    row = next(x for x in r.rows if x.model == "DS-1")  # type: ignore[attr-defined]
    assert row.notes == "https://x/ds.pdf"  # type: ignore[attr-defined]
    ws = openpyxl.load_workbook(r.output)["CCQ Inventory"]
    linked = [c.hyperlink.target for c in ws["H"] if c.hyperlink]
    assert linked == ["https://x/ds.pdf"]


# ---------------------------------------------------------------- equivalents


def test_equivalents_rows(world: sqlite3.Connection, tmp_path: Path) -> None:
    r = report(world, tmp_path, "equivalents", count_column="Qty")
    got = [(x.model, x.verkada_model, x.verkada_resolution, x.verkada_msrp) for x in r.rows]  # type: ignore[attr-defined]
    assert got == [
        ("P3245-LVE", "CD53-E", 5, 1299.0),  # outdoor dome, 2 MP rounds up to the 5 MP tier
        ("DS-1", "CB53-E", 5, None),  # no published price: blank
        ("AO-9", "", "", None),  # unresearched
        ("QNV-8080R", "CD53-E", 5, 1299.0),
        ("P3727-PLE", "CH63-E", 8, None),  # 4-lens multisensor
        ("VIP-X16", "", "", None),  # encoder: Verkada makes none
        ("SPK-1", "", "", None),
        ("FD9-V", "CD53", 5, None),  # indoor varifocal dome
    ]
    assert r.rows[7].lens_type == "varifocal"  # type: ignore[attr-defined]


@pytest.mark.parametrize("msrp", [True, False])
def test_equivalents_msrp_column_follows_the_flag(
    world: sqlite3.Connection, tmp_path: Path, msrp: bool
) -> None:
    r = report(world, tmp_path, "equivalents", msrp=msrp)
    header = r.sheets[0].table()[0]
    assert ("Verkada MSRP (USD)" in header) is msrp
    ws = openpyxl.load_workbook(r.output).worksheets[0]
    values = [[c.value for c in row] for row in ws.iter_rows()]
    if msrp:
        col = header.index("Verkada MSRP (USD)")
        by_model = {row[1]: row[col] for row in values[1:]}
        assert by_model["P3245-LVE"] == 1299 and by_model["DS-1"] is None  # blank, not 0


# ---------------------------------------------------------------- bom


def test_bom_rows_streams_and_sizing(world: sqlite3.Connection, tmp_path: Path) -> None:
    r = report(world, tmp_path, "bom")
    got = [
        (x.model, x.count, x.resolution, x.stream_count, x.stream_units, x.total_streams)  # type: ignore[attr-defined]
        for x in r.rows
    ]
    assert got == [
        ("P3245-LVE", 2, 2, 1, 1, 2),
        ("QNV-8080R", 1, 5, 1, 1, 1),
        ("P3727-PLE", 1, 8, 4, 2, 4),
        ("DS-1", 1, 4, 1, 1, 1),
        ("VIP-X16", 1, 2, 16, 1, 16),
        ("FD9-V", 1, 5, 1, 1, 1),
        ("AO-9", 1, "NOT FOUND", 1, 1, 1),  # channel count unknown: counted as 1
    ]  # SPK-1 (speaker) is left off the CC sheet
    assert r.connectors is not None
    assert r.connectors.camera_licenses == 26
    assert r.connectors.stream_units == 30  # 2+1+8+1+16+1+1
    assert r.connectors.counts == {"CC700-16TB": 0, "CC500-8TB": 1, "CC300-4TB": 1}
    assert r.connectors.leftover_stream_units == 5
    assert any("speaker" not in w and "SPK-1" in w for w in r.warnings)
    assert any("--missing-mp" in w for w in r.warnings)
    side = {r.sheets[0].get(i, 13): r.sheets[0].get(i, 14) for i in range(1, 6)}
    assert side == {
        "CC Bom": None,
        "Camera Licenses": 26,
        "CC500-8TB": 1,
        "CC300-4TB": 1,
        "Leftover Stream Units": 5,
    }


def test_bom_count_column_missing_and_encoder(world: sqlite3.Connection, tmp_path: Path) -> None:
    r = report(world, tmp_path, "bom", count_column="Qty", missing_mp=6, encoder_mp=8)
    by_model = {x.model: x for x in r.rows}  # type: ignore[attr-defined]
    assert by_model["P3245-LVE"].count == 3 and by_model["P3245-LVE"].total_streams == 3
    missing = by_model["(missing model info)"]
    assert (missing.manufacturer, missing.count, missing.resolution, missing.stream_units) == (
        "unknown",
        4,
        6,
        2,
    )
    enc = by_model["VIP-X16"]
    assert (enc.resolution, enc.stream_units, enc.total_streams) == (8, 2, 16)
    assert [x.model for x in r.rows][0:2] == ["(missing model info)", "P3245-LVE"]  # type: ignore[attr-defined]


def test_bom_replace_some_manufacturers(world: sqlite3.Connection, tmp_path: Path) -> None:
    r = report(world, tmp_path, "bom", replace=["axis,hikvision"])
    assert [x.model for x in r.rows] == ["QNV-8080R", "VIP-X16", "FD9-V", "AO-9"]  # type: ignore[attr-defined]
    assert [(x.model, x.verkada_model) for x in r.replaced] == [
        ("P3245-LVE", "CD53-E"),
        ("P3727-PLE", "CH63-E"),
        ("DS-1", "CB53-E"),
    ]
    assert r.verkada_counts == {"CD53-E": 2, "CH63-E": 1, "CB53-E": 1}
    assert [s.title for s in r.sheets] == ["CC Cameras", "Verkada Equivalents", "Assumptions"]
    vk = r.sheets[1]
    assert vk.table()[0][:8] == [
        "Manufacturer",
        "Model",
        "Count",
        "Resolution",
        "Environment",
        "Form Factor",
        "Verkada Equivalent",
        "Verkada MSRP (USD)",
    ]


def test_bom_replace_all_with_encoder_equivalent(world: sqlite3.Connection, tmp_path: Path) -> None:
    r = report(world, tmp_path, "bom", replace=["all"], encoder_equivalent="CD53-E", msrp=False)
    assert [s.title for s in r.sheets] == ["Verkada Equivalents", "Assumptions"]
    assert r.rows == [] and r.connectors is None
    replaced = {x.model: x.verkada_model for x in r.replaced}
    assert replaced["VIP-X16"] == "CD53-E"
    assert replaced["SPK-1"] == ""  # replaced too: exclusion applies to the CC sheet only
    assert "Verkada MSRP (USD)" not in r.sheets[0].table()[0]
    assert any("SPK-1" in w for w in r.warnings)


def test_bom_unknown_replace_name_is_a_usage_error(
    world: sqlite3.Connection, tmp_path: Path
) -> None:
    with pytest.raises(UsageError, match="did you mean 'Axis'"):
        report(world, tmp_path, "bom", replace=["axsi"])


# ---------------------------------------------------------------- shared pipeline


@pytest.mark.parametrize("kind", reports.KINDS)
def test_every_workbook_has_assumptions(
    world: sqlite3.Connection, tmp_path: Path, kind: reports.Kind
) -> None:
    r = report(
        world,
        tmp_path,
        kind,
        count_column="Qty",
        assumptions=[reports.Assumption("report.count_column", "Qty", "flag")],
    )
    wb = openpyxl.load_workbook(r.output)
    assert wb.sheetnames[-1] == "Assumptions"
    rows = {row[0]: row[1:] for row in wb["Assumptions"].iter_rows(values_only=True)}
    assert rows["report.count_column"] == ("Qty", "flag")
    assert rows["counting"][0] == "column 4 (Qty)"
    assert rows["unresearched models"][0] == "1"


@pytest.mark.parametrize(
    ("cells", "message"),
    [
        (["x"], "invalid quantity"),
        (["-1"], "invalid quantity"),
        (["1.5"], "invalid quantity"),
        ([""], "row 2: (empty)"),
    ],
)
def test_invalid_counts_are_usage_errors_before_any_work(
    conn: sqlite3.Connection, tmp_path: Path, cells: list[str], message: str
) -> None:
    src = write_csv(
        tmp_path / "bad.csv", [["Manufacturer", "Model", "Qty"], ["Axis", "P1", *cells]]
    )
    req = reports.ReportRequest(
        "bom", src, tmp_path / "o.xlsx", spec=["form_factor"], count_column="Qty"
    )
    with pytest.raises(UsageError, match=message.replace("(", r"\(").replace(")", r"\)")):
        reports.prepare(req)
    assert cameras.list_cameras(conn, cameras.ListQuery()) == []


def test_unknown_count_column_is_a_usage_error(tmp_path: Path) -> None:
    req = reports.ReportRequest(
        "ccq", inventory(tmp_path), tmp_path / "o.xlsx", spec=["form_factor"], count_column="Nope"
    )
    with pytest.raises(UsageError, match="no column named 'Nope'"):
        reports.prepare(req)


def test_rerunning_a_report_changes_no_cameras(world: sqlite3.Connection, tmp_path: Path) -> None:
    report(world, tmp_path, "compatibility")
    before = [
        (c.manufacturer, c.model, c.status)
        for c in cameras.list_cameras(world, cameras.ListQuery())
    ]
    report(world, tmp_path, "compatibility")
    after = [
        (c.manufacturer, c.model, c.status)
        for c in cameras.list_cameras(world, cameras.ListQuery())
    ]
    assert before == after


# ---------------------------------------------------------------- CLI


def test_cli_report_prints_only_the_output_path(cli: CliRun) -> None:
    write_csv(cli.cwd / "site.csv", INVENTORY)
    result = cli("report", "compatibility", "site.csv", "--spec", "rtsp", "--count-column", "Qty")
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [str((cli.cwd / "site.compatibility.xlsx").resolve())]
    assert "synced HCL (4 entries)" in result.stderr  # never synced: the report synced first
    assert "next: evalens research run" in result.stderr
    assert (cli.cwd / "site.compatibility.xlsx").is_file()


def test_cli_report_strict_exits_3_on_unmatched_rows(cli: CliRun) -> None:
    write_csv(cli.cwd / "site.csv", INVENTORY)
    result = cli("report", "ccq", "site.csv", "--spec", "rtsp", "--strict", "-o", "form.xlsx")
    assert result.exit_code == 3
    assert (cli.cwd / "form.xlsx").is_file()


def test_cli_report_offline_warns_and_proceeds(cli: CliRun, tmp_path: Path) -> None:
    write_csv(cli.cwd / "site.csv", INVENTORY)
    offline = {"EVALENS_HCL_URL": (tmp_path / "unreachable.html").as_uri()}
    result = cli("report", "equivalents", "site.csv", "--spec", "rtsp", env=offline)
    assert result.exit_code == 0
    assert "warning: HCL sync failed, proceeding with no HCL data" in result.stderr


def test_cli_report_usage_errors(cli: CliRun) -> None:
    write_csv(cli.cwd / "site.csv", INVENTORY)
    assert cli("report", "bom", "missing.csv").exit_code == 2
    result = cli("report", "bom", "site.csv", "--spec", "rtsp", "--replace", "axsi")
    assert result.exit_code == 2 and "did you mean 'Axis'" in result.stderr
    assert (
        cli("report", "bom", "site.csv", "--spec", "rtsp", "--count-column", "Name").exit_code == 2
    )
    assert cli("report", "bom", "site.csv", "--spec", "rtsp", "--missing-mp", "0").exit_code == 2


def test_cli_report_settings_come_from_evalens_toml(cli: CliRun) -> None:
    write_csv(cli.cwd / "site.csv", INVENTORY)
    (cli.cwd / "evalens.toml").write_text('[report]\ncount_column = "Qty"\nmissing_mp = 3\n')
    result = cli("report", "bom", "site.csv", "--spec", "rtsp")
    assert result.exit_code == 0, result.stderr
    wb = openpyxl.load_workbook(cli.cwd / "site.bom.xlsx")
    rows = {row[0]: row[1:] for row in wb["Assumptions"].iter_rows(values_only=True)}
    assert rows["report.count_column"] == ("Qty", str(cli.cwd / "evalens.toml"))
    assert rows["report.missing_mp"] == ("3", str(cli.cwd / "evalens.toml"))
