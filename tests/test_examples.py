"""The shipped example spreadsheet: synthetic by construction, full path runs.

The manufacturers, models, and site names in examples/example-inventory.xlsx
are invented. This test pins the exact contents so a real customer name or
camera list cannot slip into the example unnoticed, and runs the definition
of done smoke path (import, list, every report) against it.
"""

from pathlib import Path

import openpyxl

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "example-inventory.xlsx"

EXPECTED_ROWS = [
    ["Name", "Manufacturer", "Model", "Qty"],
    ["Lobby", "Acme Optics", "AO-9", 2],
    ["Yard", "Acme Optics", "AO-4D", 1],
    ["Gate", "Acme Optics", "BX-2", 3],
    ["Roof", "Northlight Imaging", "NL-720", 1],
    ["Dock", "Northlight Imaging", "NL-35T", 2],
]


def test_example_contents_are_exactly_the_invented_rows() -> None:
    wb = openpyxl.load_workbook(EXAMPLE)
    ws = wb.active
    assert ws is not None
    rows = [list(row) for row in ws.iter_rows(values_only=True)]
    assert rows == EXPECTED_ROWS


def test_example_imports_and_lists(cli) -> None:  # type: ignore[no-untyped-def]
    result = cli("import", str(EXAMPLE), "--spec", "rtsp")
    assert result.exit_code == 0, result.stdout
    cameras = cli.json("camera", "list", "--json")
    got = sorted((c["manufacturer"], c["model"]) for c in cameras)
    assert got == [
        ("Acme Optics", "AO-4D"),
        ("Acme Optics", "AO-9"),
        ("Acme Optics", "BX-2"),
        ("Northlight Imaging", "NL-35T"),
        ("Northlight Imaging", "NL-720"),
    ]


def test_example_runs_every_report(cli, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    for kind in ("bom", "compatibility", "ccq", "equivalents"):
        out = tmp_path / f"example.{kind}.xlsx"
        result = cli("report", kind, str(EXAMPLE), "--spec", "rtsp", "-o", str(out), "--no-open")
        assert result.exit_code == 0, (kind, result.stdout)
        assert out.is_file()
