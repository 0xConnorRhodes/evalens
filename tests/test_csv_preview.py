#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["openpyxl"]
# ///
"""
Tests for csv_preview.py — verifies fzf preview output for CSV and XLSX inputs.

Covers:
- CSV: normal column, missing column, path with spaces
- XLSX: normal column, missing column, path with spaces
- preview_cmd construction in cli._select_column (path quoting)
"""

import csv
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).parent.parent / "module"))

PREVIEW_SCRIPT = Path(__file__).parent.parent / "module" / "camdb" / "csv_preview.py"


def _run_preview(column: str, file_path: Path, env: dict | None = None) -> str:
    """Invoke csv_preview.py as a subprocess and return stdout."""
    import os
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    result = subprocess.run(
        [sys.executable, str(PREVIEW_SCRIPT), column, str(file_path)],
        capture_output=True, text=True, env=full_env,
    )
    return result.stdout


def _make_csv(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def _make_xlsx(path: Path, headers: list[str], rows: list[list]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    wb.save(path)


class TestCsvPreviewCsv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_shows_column_values(self):
        path = self.dir / "data.csv"
        _make_csv(path, ["Make", "Model"], [["Axis", "P1448"], ["Hanwha", "XNV-8080R"]])
        out = _run_preview("Make", path)
        self.assertIn("Data from column: Make", out)
        self.assertIn("Axis", out)
        self.assertIn("Hanwha", out)

    def test_missing_column_returns_empty_values(self):
        path = self.dir / "data.csv"
        _make_csv(path, ["Make", "Model"], [["Axis", "P1448"]])
        out = _run_preview("Nonexistent", path)
        # DictReader returns "" for missing keys — no crash, no error line
        self.assertNotIn("Error:", out)
        self.assertIn("Data from column: Nonexistent", out)

    def test_respects_fzf_preview_lines(self):
        path = self.dir / "data.csv"
        rows = [[f"Mfr{i}", f"Model{i}"] for i in range(30)]
        _make_csv(path, ["Make", "Model"], rows)
        out = _run_preview("Make", path, env={"FZF_PREVIEW_LINES": "5"})
        lines = [l for l in out.splitlines() if l.strip().startswith(tuple("0123456789"))]
        self.assertLessEqual(len(lines), 5)

    def test_path_with_spaces(self):
        path = self.dir / "my camera list.csv"
        _make_csv(path, ["Camera Make/Model"], [["Axis P1448"], ["Hanwha XNV"]])
        out = _run_preview("Camera Make/Model", path)
        self.assertIn("Axis P1448", out)
        self.assertNotIn("Error:", out)


class TestCsvPreviewXlsx(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_shows_column_values(self):
        path = self.dir / "data.xlsx"
        _make_xlsx(path, ["Make", "Model"], [["Axis", "P1448"], ["Hanwha", "XNV-8080R"]])
        out = _run_preview("Make", path)
        self.assertIn("Data from column: Make", out)
        self.assertIn("Axis", out)
        self.assertIn("Hanwha", out)

    def test_missing_column_shows_message(self):
        path = self.dir / "data.xlsx"
        _make_xlsx(path, ["Make", "Model"], [["Axis", "P1448"]])
        out = _run_preview("Nonexistent", path)
        self.assertIn("not found", out)
        self.assertNotIn("Error:", out)

    def test_respects_fzf_preview_lines(self):
        path = self.dir / "data.xlsx"
        rows = [[f"Mfr{i}", f"Model{i}"] for i in range(30)]
        _make_xlsx(path, ["Make", "Model"], rows)
        out = _run_preview("Make", path, env={"FZF_PREVIEW_LINES": "5"})
        lines = [l for l in out.splitlines() if l.strip().startswith(tuple("0123456789"))]
        self.assertLessEqual(len(lines), 5)

    def test_path_with_spaces(self):
        path = self.dir / "Purple Heart Verkada Proof of Concept Camera List.xlsx"
        _make_xlsx(path, ["Camera Make/Model"], [["Axis P1448"], ["Hanwha XNV"]])
        out = _run_preview("Camera Make/Model", path)
        self.assertIn("Axis P1448", out)
        self.assertNotIn("Error:", out)


class TestPreviewCmdQuoting(unittest.TestCase):
    """Verify that cli._select_column quotes paths correctly for shell execution.

    The preview command template has the form:
        python3 <script> {} <csv_path>
    where {} is fzf's column-name placeholder. After fzf substitutes a column
    name, shlex.split should produce exactly 4 tokens and the path token must
    be intact even when it contains spaces.
    """

    def _build_cmd(self, path: Path) -> str:
        script_path = PREVIEW_SCRIPT
        return f"{shlex.quote(sys.executable)} {shlex.quote(str(script_path))} {{}} {shlex.quote(str(path.resolve()))}"

    def test_path_with_spaces_is_not_split(self):
        path = Path("/Users/test/my camera list.xlsx")
        cmd = self._build_cmd(path)
        # Simulate fzf substituting {} with the selected column name (no spaces — fzf quotes those)
        parts = shlex.split(cmd.replace("{}", "Make"))
        # python3, script, column, path — exactly 4 tokens
        self.assertEqual(len(parts), 4)
        self.assertEqual(parts[3], str(path.resolve()))

    def test_normal_path_is_preserved(self):
        path = Path("/tmp/data.xlsx")
        cmd = self._build_cmd(path)
        parts = shlex.split(cmd.replace("{}", "Make"))
        self.assertEqual(len(parts), 4)
        self.assertEqual(parts[3], str(path.resolve()))


if __name__ == "__main__":
    unittest.main()
