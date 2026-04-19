#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["openpyxl", "xlsxwriter"]
# ///
"""
Tests for research_sheet.py — verifies xlsxwriter output.

Key assertions:
- Output is valid XLSX
- "On Verkada HCL" column values are booleans (True/False), not strings
- Other columns contain the expected string/int values
- Header row matches fieldnames
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import openpyxl
import yaml

sys.path.insert(0, str(Path(__file__).parent.parent / "module"))

from meta_db.research_sheet import generate_research_sheet


VERKADA_ENTRIES = [
    {
        "manufacturer": "verkada",
        "model": "CD43",
        "resolution": "2MP",
        "environment": "indoor",
        "form_factor": "dome",
        "varifocal": False,
    },
    {
        "manufacturer": "verkada",
        "model": "CD63",
        "resolution": "8MP",
        "environment": "indoor",
        "form_factor": "dome",
        "varifocal": False,
    },
]

AXIS_ENTRIES = [
    {
        "manufacturer": "axis",
        "model": "P3245-V",
        "resolution": "2MP",
        "environment": "indoor",
        "form_factor": "dome",
        "varifocal": False,
        "verkada_hcl": {"listed": True},
        "onvif_profile": ["S"],
    },
    {
        "manufacturer": "axis",
        "model": "Q6135-LE",
        "resolution": "8MP",
        "environment": "outdoor",
        "form_factor": "bullet",
        "varifocal": True,
        "verkada_hcl": {"listed": False},
    },
]

AXIS_ONVIF_ONLY = [
    {
        "manufacturer": "axis",
        "model": "ONVIF-ONLY",
        "resolution": "2MP",
        "environment": "indoor",
        "form_factor": "dome",
        "varifocal": False,
        "onvif_profile": ["S"],
    },
]


def _make_axis_lookup():
    lookup = {}
    for entry in AXIS_ENTRIES:
        lookup[entry["model"]] = entry
    return lookup


def _make_axis_onvif_only_lookup():
    lookup = {}
    for entry in AXIS_ONVIF_ONLY:
        lookup[entry["model"]] = entry
    return lookup


def _make_data_dir(tmp: Path) -> Path:
    data_dir = tmp / "data"
    data_dir.mkdir()
    meta_dir = data_dir / "meta"
    meta_dir.mkdir()
    with open(meta_dir / "alternate_manufacturer_names.yml", "w") as f:
        yaml.dump({}, f)
    return data_dir


class TestResearchSheetXlsx(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data_dir = _make_data_dir(Path(self.tmp))
        self.output_path = Path(self.tmp) / "output-research_sheet.xlsx"
        self.model_counts = {
            ("P3245-V", "Axis"): 5,
            ("Q6135-LE", "Axis"): 2,
        }

    def _run(self):
        with (
            patch("meta_db.research_sheet.load_entries", return_value=VERKADA_ENTRIES),
            patch(
                "meta_db.research_sheet.load_as_lookup",
                return_value=_make_axis_lookup(),
            ),
        ):
            generate_research_sheet(self.model_counts, self.data_dir, self.output_path)
        return openpyxl.load_workbook(self.output_path).active

    def test_output_file_is_valid_xlsx(self):
        with (
            patch("meta_db.research_sheet.load_entries", return_value=VERKADA_ENTRIES),
            patch(
                "meta_db.research_sheet.load_as_lookup",
                return_value=_make_axis_lookup(),
            ),
        ):
            generate_research_sheet(self.model_counts, self.data_dir, self.output_path)
        self.assertTrue(self.output_path.exists())
        wb = openpyxl.load_workbook(self.output_path)
        self.assertIsNotNone(wb.active)

    def test_header_row_matches_fieldnames(self):
        ws = self._run()
        expected = [
            "Manufacturer",
            "Model",
            "Count",
            "Lens Type",
            "Environment",
            "Form Factor",
            "Resolution",
            "Verkada Equivalent",
            "On Verkada HCL",
            "ONVIF-S",
            "Known Compatible",
        ]
        headers = [ws.cell(1, col).value for col in range(1, len(expected) + 1)]
        self.assertEqual(headers, expected)

    def test_hcl_column_values_are_booleans_not_strings(self):
        ws = self._run()
        hcl_col = 9
        for row_idx in range(2, ws.max_row + 1):
            value = ws.cell(row_idx, hcl_col).value
            self.assertIsInstance(
                value,
                bool,
                msg=f"Row {row_idx}: expected bool, got {type(value).__name__!r} ({value!r})",
            )

    def test_hcl_true_for_listed_camera(self):
        ws = self._run()
        model_col = 2
        hcl_col = 9
        hcl_by_model = {
            ws.cell(r, model_col).value: ws.cell(r, hcl_col).value
            for r in range(2, ws.max_row + 1)
        }
        self.assertIs(hcl_by_model["P3245-V"], True)

    def test_hcl_false_for_unlisted_camera(self):
        ws = self._run()
        model_col = 2
        hcl_col = 9
        hcl_by_model = {
            ws.cell(r, model_col).value: ws.cell(r, hcl_col).value
            for r in range(2, ws.max_row + 1)
        }
        self.assertIs(hcl_by_model["Q6135-LE"], False)

    def test_count_column_is_integer(self):
        ws = self._run()
        count_col = 3
        for row_idx in range(2, ws.max_row + 1):
            value = ws.cell(row_idx, count_col).value
            self.assertIsInstance(
                value,
                int,
                msg=f"Row {row_idx}: expected int, got {type(value).__name__!r}",
            )

    def test_row_count_matches_model_counts(self):
        ws = self._run()
        self.assertEqual(ws.max_row, 1 + len(self.model_counts))

    def test_rows_sorted_by_count_descending(self):
        ws = self._run()
        count_col = 3
        counts = [ws.cell(r, count_col).value for r in range(2, ws.max_row + 1)]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_camera_with_no_db_entry_has_empty_specs(self):
        model_counts = {("UNKNOWN-9999", "Axis"): 1}
        with (
            patch("meta_db.research_sheet.load_entries", return_value=VERKADA_ENTRIES),
            patch(
                "meta_db.research_sheet.load_as_lookup",
                return_value=_make_axis_lookup(),
            ),
        ):
            generate_research_sheet(model_counts, self.data_dir, self.output_path)
        wb = openpyxl.load_workbook(self.output_path)
        ws = wb.active
        self.assertEqual(ws.max_row, 2)
        hcl_col = 9
        self.assertIs(ws.cell(2, hcl_col).value, False)
        onvif_s_col = 10
        self.assertIs(ws.cell(2, onvif_s_col).value, False)
        known_compatible_col = 11
        self.assertIs(ws.cell(2, known_compatible_col).value, False)

    def test_string_columns_are_not_boolean(self):
        ws = self._run()
        string_cols = [1, 2, 4, 5, 6, 7, 8]
        for row_idx in range(2, ws.max_row + 1):
            for col_idx in string_cols:
                value = ws.cell(row_idx, col_idx).value
                self.assertNotIsInstance(
                    value,
                    bool,
                    msg=f"Row {row_idx}, col {col_idx}: unexpected bool {value!r}",
                )

    def test_onvif_s_column_values_are_booleans(self):
        ws = self._run()
        onvif_s_col = 10
        for row_idx in range(2, ws.max_row + 1):
            value = ws.cell(row_idx, onvif_s_col).value
            self.assertIsInstance(
                value,
                bool,
                msg=f"Row {row_idx}: expected bool, got {type(value).__name__!r} ({value!r})",
            )

    def test_onvif_s_true_for_profile_s_camera(self):
        ws = self._run()
        model_col = 2
        onvif_s_col = 10
        onvif_by_model = {
            ws.cell(r, model_col).value: ws.cell(r, onvif_s_col).value
            for r in range(2, ws.max_row + 1)
        }
        self.assertIs(onvif_by_model["P3245-V"], True)

    def test_onvif_s_false_for_no_profile_s_camera(self):
        ws = self._run()
        model_col = 2
        onvif_s_col = 10
        onvif_by_model = {
            ws.cell(r, model_col).value: ws.cell(r, onvif_s_col).value
            for r in range(2, ws.max_row + 1)
        }
        self.assertIs(onvif_by_model["Q6135-LE"], False)

    def test_known_compatible_column_values_are_booleans(self):
        ws = self._run()
        known_compatible_col = 11
        for row_idx in range(2, ws.max_row + 1):
            value = ws.cell(row_idx, known_compatible_col).value
            self.assertIsInstance(
                value,
                bool,
                msg=f"Row {row_idx}: expected bool, got {type(value).__name__!r} ({value!r})",
            )

    def test_known_compatible_true_for_hcl_camera(self):
        ws = self._run()
        model_col = 2
        known_compatible_col = 11
        by_model = {
            ws.cell(r, model_col).value: ws.cell(r, known_compatible_col).value
            for r in range(2, ws.max_row + 1)
        }
        self.assertIs(by_model["P3245-V"], True)

    def test_known_compatible_true_for_onvif_s_camera(self):
        with (
            patch("meta_db.research_sheet.load_entries", return_value=VERKADA_ENTRIES),
            patch(
                "meta_db.research_sheet.load_as_lookup",
                return_value=_make_axis_onvif_only_lookup(),
            ),
        ):
            model_counts = {("ONVIF-ONLY", "Axis"): 1}
            generate_research_sheet(model_counts, self.data_dir, self.output_path)
        wb = openpyxl.load_workbook(self.output_path)
        ws = wb.active
        self.assertIs(ws.cell(2, 11).value, True)

    def test_known_compatible_false_when_neither(self):
        ws = self._run()
        model_col = 2
        known_compatible_col = 11
        by_model = {
            ws.cell(r, model_col).value: ws.cell(r, known_compatible_col).value
            for r in range(2, ws.max_row + 1)
        }
        self.assertIs(by_model["Q6135-LE"], False)


if __name__ == "__main__":
    unittest.main()
