"""A small sheet model the reports build, and its .xlsx writer.

Reports describe their sheets as cells, merges, dropdowns, links, and
fills; tests read that model for row data, and the writer is the only
place openpyxl styling lives.
"""

import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from evalens.services.errors import ServiceError

FILL_HEX = {"green": "C6EFCE", "yellow": "FFEB9C", "red": "FFC7CE"}

Cell = tuple[int, int]  # (row, column), 1-based


@dataclass
class Sheet:
    title: str
    cells: dict[Cell, object] = field(default_factory=dict)
    bold: set[Cell] = field(default_factory=set)
    links: dict[Cell, str] = field(default_factory=dict)
    fills: dict[Cell, str] = field(default_factory=dict)
    merges: list[tuple[int, int, int, int]] = field(default_factory=list)  # r1, c1, r2, c2
    dropdowns: list[tuple[tuple[str, ...], str]] = field(default_factory=list)  # options, range
    widths: dict[int, float] = field(default_factory=dict)  # fixed widths; others auto-fit
    font_size: float | None = None

    def put(self, row: int, col: int, value: object, *, bold: bool = False) -> None:
        if value is None or value == "":
            self.cells.pop((row, col), None)
        else:
            self.cells[(row, col)] = value
        if bold:
            self.bold.add((row, col))

    def put_row(
        self, row: int, values: Sequence[object], *, start: int = 1, bold: bool = False
    ) -> None:
        for i, v in enumerate(values):
            self.put(row, start + i, v, bold=bold)

    def get(self, row: int, col: int) -> object:
        return self.cells.get((row, col))

    @property
    def max_row(self) -> int:
        return max((r for r, _ in self.cells), default=0)

    def table(self, first_col: int = 1, last_col: int | None = None) -> list[list[object]]:
        """Rows 1..max of columns ``first_col..last_col`` (header included), as values."""
        if last_col is None:
            last_col = max((c for _, c in self.cells), default=0)
        rows = []
        for r in range(1, self.max_row + 1):
            rows.append([self.cells.get((r, c)) for c in range(first_col, last_col + 1)])
        return rows


def write(sheets: Sequence[Sheet], path: Path) -> Path:
    """Write ``sheets`` to ``path`` atomically (temp file, then rename)."""
    from openpyxl import Workbook  # heavy: imported only when writing
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    wb.remove(wb.active)
    for sheet in sheets:
        ws = wb.create_sheet(sheet.title)
        size = sheet.font_size
        for (r, c), value in sorted(sheet.cells.items()):
            cell = ws.cell(row=r, column=c, value=value)
            bold = (r, c) in sheet.bold
            if bold or size:
                cell.font = Font(bold=bold, size=size) if size else Font(bold=bold)
        for (r, c), url in sheet.links.items():
            ws.cell(row=r, column=c).hyperlink = url
        for (r, c), color in sheet.fills.items():
            ws.cell(row=r, column=c).fill = PatternFill(fill_type="solid", fgColor=FILL_HEX[color])
        for r1, c1, r2, c2 in sheet.merges:
            ws.merge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)
        for options, sqref in sheet.dropdowns:
            dv = DataValidation(
                type="list", formula1='"' + ",".join(options) + '"', allow_blank=True
            )
            ws.add_data_validation(dv)
            dv.add(sqref)
        scale = (size or 11) / 11
        longest: dict[int, int] = {}
        for (_, c), value in sheet.cells.items():
            longest[c] = max(longest.get(c, 0), len(str(value)))
        for c in range(1, max(list(longest) + list(sheet.widths), default=0) + 1):
            width = sheet.widths.get(c)
            if width is None:
                if c not in longest:
                    continue
                width = longest[c] * scale + 2
            ws.column_dimensions[get_column_letter(c)].width = width
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(fd)
    try:
        wb.save(tmp)
        Path(tmp).replace(path)
    except OSError as exc:
        Path(tmp).unlink(missing_ok=True)
        raise ServiceError(f"cannot write {path}: {type(exc).__name__}: {exc}") from exc
    return path
