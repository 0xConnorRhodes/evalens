"""One golden-file layout test per report (quality.md), including the CCQ form layout.

The signature is structure, not styling: sheet order and names, every
header and side-summary label with its cell, merged ranges, dropdowns, and
which columns hold links. Regenerate after an intended change with
``CAMDB_UPDATE_GOLDEN=1 uv run pytest tests/test_report_layout.py``.
"""

import json
import os
import sqlite3
from pathlib import Path

import openpyxl
import pytest

from camdb.services import reports
from tests.report_fixtures import populate, report

GOLDEN = Path(__file__).resolve().parent / "golden"

CASES: dict[str, tuple[reports.Kind, dict[str, object]]] = {
    "bom": ("bom", {"count_column": "Qty", "missing_mp": 4}),
    "bom-replace": ("bom", {"replace": ["axis"], "encoder_equivalent": "CD53-E"}),
    "compatibility": ("compatibility", {}),
    "ccq": ("ccq", {"count_column": "Qty"}),
    "equivalents": ("equivalents", {}),
}


def signature(path: Path) -> dict[str, object]:
    wb = openpyxl.load_workbook(path)
    sheets = []
    for ws in wb.worksheets:
        header = {c.coordinate: c.value for c in ws[1] if c.value is not None}
        labels = {}
        if ws.title != "Assumptions":
            # Side summaries: text cells right of the header row's table.
            table_end = max(
                (c.column for c in ws[1] if c.value is not None and c.column <= 11),
                default=0,
            )
            for row in ws.iter_rows(min_row=2):
                for c in row:
                    if c.column > table_end + 1 and isinstance(c.value, str):
                        labels[c.coordinate] = c.value
        else:
            labels = {f"A{c.row}": c.value for c in ws["A"][1:]}
        sheets.append(
            {
                "title": ws.title,
                "header": header,
                "labels": labels,
                "rows": ws.max_row,
                "merged": sorted(str(r) for r in ws.merged_cells.ranges),
                "dropdowns": [
                    {"formula": dv.formula1, "range": str(dv.sqref)}
                    for dv in ws.data_validations.dataValidation
                ],
                "link_columns": sorted(
                    {c.column_letter for row in ws.iter_rows() for c in row if c.hyperlink}
                ),
                "fixed_widths": {
                    k: v.width
                    for k, v in sorted(ws.column_dimensions.items())
                    if ws.title == "CCQ Inventory" and v.width and v.width < 5
                },
            }
        )
    return {"sheets": sheets}


@pytest.mark.parametrize("case", CASES)
def test_layout_matches_golden(conn: sqlite3.Connection, tmp_path: Path, case: str) -> None:
    populate(conn)
    conn.execute(
        "INSERT INTO datasheet (id, url, fetched_via)"
        " VALUES (1, 'https://example.com/ds.pdf', 'direct')"
    )
    conn.execute("UPDATE camera SET datasheet_id = 1 WHERE model IN ('DS-1', 'QNV-8080R')")
    kind, kw = CASES[case]
    result = report(conn, tmp_path, kind, **kw)
    got = signature(result.output)
    golden = GOLDEN / f"{case}.json"
    if os.environ.get("CAMDB_UPDATE_GOLDEN") or not golden.exists():
        golden.write_text(json.dumps(got, indent=2, ensure_ascii=False) + "\n")
    assert got == json.loads(golden.read_text())
