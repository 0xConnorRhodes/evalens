import csv

import openpyxl
import pytest
from pymongo import MongoClient

from modules.camera_processing import MONGO_COLL, MONGO_URI
from modules.compatibility_report import _compatibility, _process_single_report

TEST_DB = "camdb_test"


@pytest.fixture
def mongo_coll():
    client = MongoClient(MONGO_URI)
    client.drop_database(TEST_DB)
    coll = client[TEST_DB][MONGO_COLL]
    yield coll
    client.drop_database(TEST_DB)
    client.close()


def _make_csv(rows, tmp_path):
    path = str(tmp_path / "test.csv")
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        for row in rows:
            writer.writerow(row)
    return path


class TestCompatibility:
    def test_listed_on_hcl_wins(self):
        doc = {
            "verkada_hcl": {"listed": True},
            "onvif": {"status": "supported", "profiles": ["S"]},
            "rtsp": {"supported": True},
        }
        assert _compatibility(doc) == "listed on Verkada hcl"

    def test_onvif_profile_s(self):
        doc = {"verkada_hcl": {"listed": False}, "onvif": {"status": "supported", "profiles": ["S", "G"]}}
        assert _compatibility(doc) == "onvif profile s supported"

    def test_onvif_supported_without_s_falls_through(self):
        doc = {"verkada_hcl": {"listed": False}, "onvif": {"status": "supported", "profiles": ["G"]}}
        assert _compatibility(doc) == "not compatible"

    def test_onvif_unspecified(self):
        doc = {"verkada_hcl": {"listed": False}, "onvif": {"status": "unspecified"}}
        assert _compatibility(doc) == "onvif profiles unspecified"

    def test_rtsp_supported_when_no_onvif(self):
        doc = {"verkada_hcl": {"listed": False}, "rtsp": {"supported": True}}
        assert _compatibility(doc) == "rtsp supported"

    def test_rtsp_supported_when_onvif_unsupported(self):
        doc = {"verkada_hcl": {"listed": False}, "onvif": {"status": "unsupported"}, "rtsp": {"supported": True}}
        assert _compatibility(doc) == "rtsp supported"

    def test_not_compatible(self):
        assert _compatibility({"verkada_hcl": {"listed": False}}) == "not compatible"
        assert _compatibility(None) == "not compatible"
        assert _compatibility({}) == "not compatible"


class TestProcessSingleReport:
    def _setup_db(self, coll):
        coll.insert_one(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 2.0},
                "form_factor": "dome",
                "environment": "indoor",
                "verkada_hcl": {"listed": True},
            }
        )
        coll.insert_one(
            {
                "manufacturer": "hanwha",
                "model": "XNO-8082R",
                "resolution": {"megapixels": 5.0},
                "form_factor": "bullet",
                "environment": "outdoor",
                "onvif": {"status": "supported", "profiles": ["S"]},
                "verkada_hcl": {"listed": False},
            }
        )

    def test_report_columns_and_compatibility(self, mongo_coll, tmp_path):
        from unittest.mock import patch

        self._setup_db(mongo_coll)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front 10.0.0.1", "AXIS P3738-PLE"),
                ("Back 10.0.0.2", "Hanwha XNO-8082R"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            result = _process_single_report(csv_path, output_path, True, mongo_coll)

        assert result is True

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        assert rows[0][:7] == (
            "Manufacturer",
            "Model",
            "Count",
            "Resolution",
            "Environment",
            "Form Factor",
            "Compatibility",
        )
        by_model = {r[1]: r for r in rows[1:]}
        assert by_model["P3738-PLE"][6] == "listed on Verkada hcl"
        assert by_model["XNO-8082R"][6] == "onvif profile s supported"

    def test_no_db_entry_is_not_compatible(self, mongo_coll, tmp_path):
        from unittest.mock import patch

        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front 10.0.0.1", "Axis UNK-MODEL"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(csv_path, output_path, True, mongo_coll)

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        assert rows[1][6] == "not compatible"

    def test_blank_and_unmatched_rows_auto_included(self, mongo_coll, tmp_path):
        from unittest.mock import patch

        # Two blank model rows + one unrecognized manufacturer value (appears
        # twice) + one matched camera.
        self._setup_db(mongo_coll)  # adds axis P3738-PLE
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front 10.0.0.1", "AXIS P3738-PLE"),
                ("Back 10.0.0.2", ""),
                ("Side 10.0.0.3", ""),
                ("Lot 10.0.0.4", "WeirdCam 9000"),
                ("Gate 10.0.0.5", "WeirdCam 9000"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(csv_path, output_path, True, mongo_coll)

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))

        # Blank row: empty mfr, model = "BLANK", count = 2, not compatible.
        blank_rows = [r for r in rows[1:] if r[1] == "BLANK"]
        assert len(blank_rows) == 1
        assert not blank_rows[0][0]
        assert blank_rows[0][2] == 2
        assert blank_rows[0][6] == "not compatible"

        # Unmatched row: empty mfr, model = "WeirdCam 9000", count = 2.
        weird_rows = [r for r in rows[1:] if r[1] == "WeirdCam 9000"]
        assert len(weird_rows) == 1
        assert not weird_rows[0][0]
        assert weird_rows[0][2] == 2
        assert weird_rows[0][6] == "not compatible"

    def test_summary_lists_blank_and_unmatched_counts(
        self, mongo_coll, tmp_path, capsys
    ):
        from unittest.mock import patch

        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Back 10.0.0.2", ""),
                ("Lot 10.0.0.4", "WeirdCam 9000"),
                ("Gate 10.0.0.5", "WeirdCam 9000"),
                ("Door 10.0.0.6", "Mystery Cam"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(csv_path, output_path, True, mongo_coll)

        out = capsys.readouterr().out
        assert "Blank items: 1" in out
        assert '"WeirdCam 9000": 2' in out
        assert '"Mystery Cam": 1' in out

    def test_compatibility_column_color_fill(self, mongo_coll, tmp_path):
        from unittest.mock import patch

        from modules.compatibility_report import _compatibility_fills

        self._setup_db(mongo_coll)  # axis P3738-PLE (listed), hanwha XNO-8082R (profile S)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front", "AXIS P3738-PLE"),        # listed on Verkada hcl -> green
                ("Back", "Hanwha XNO-8082R"),       # onvif profile s -> green
                ("Side", ""),                       # BLANK -> not compatible -> red
                ("Lot", "WeirdCam 9000"),           # unmatched -> not compatible -> red
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(csv_path, output_path, True, mongo_coll)

        green = _compatibility_fills()["listed on Verkada hcl"].fgColor.rgb
        red = _compatibility_fills()["not compatible"].fgColor.rgb

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        for row in ws.iter_rows(min_row=2, values_only=False):
            model = row[1].value
            fill_rgb = row[6].fill.fgColor.rgb
            if model in ("P3738-PLE", "XNO-8082R"):
                assert fill_rgb == green, model
            elif model in ("BLANK", "WeirdCam 9000"):
                assert fill_rgb == red, model

    def test_header_bold_and_font_size_and_autowidth(self, mongo_coll, tmp_path):
        from unittest.mock import patch

        self._setup_db(mongo_coll)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(csv_path, output_path, True, mongo_coll)

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active

        # Header row is bold and size 16.
        header_cell = ws.cell(row=1, column=1)
        assert header_cell.font.bold is True
        assert header_cell.font.size == 16

        # Body cells are size 16, not bold.
        body_cell = ws.cell(row=2, column=1)
        assert body_cell.font.size == 16
        assert body_cell.font.bold is False

        # Every column has an explicit width wider than its longest text.
        from openpyxl.utils import get_column_letter

        for col_idx in range(1, ws.max_column + 1):
            letter = get_column_letter(col_idx)
            width = ws.column_dimensions[letter].width
            assert width is not None and width > 0
            longest = max(
                len(str(ws.cell(row=r, column=col_idx).value or ""))
                for r in range(1, ws.max_row + 1)
            )
            assert width >= longest

    def test_summary_section_counts(self, mongo_coll, tmp_path):
        from unittest.mock import patch

        mongo_coll.insert_many(
            [
                {
                    "manufacturer": "axis",
                    "model": "P3738-PLE",
                    "resolution": {"megapixels": 2.0},
                    "form_factor": "dome",
                    "environment": "indoor",
                    "verkada_hcl": {"listed": True},
                },
                {
                    "manufacturer": "hanwha",
                    "model": "XNO-8082R",
                    "resolution": {"megapixels": 5.0},
                    "form_factor": "bullet",
                    "environment": "outdoor",
                    "onvif": {"status": "supported", "profiles": ["S"]},
                    "verkada_hcl": {"listed": False},
                },
                {
                    "manufacturer": "advidia",
                    "model": "A-54-OD",
                    "resolution": {"megapixels": 3.0},
                    "form_factor": "bullet",
                    "environment": "outdoor",
                    "onvif": {"status": "unspecified"},
                    "verkada_hcl": {"listed": False},
                },
            ]
        )
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("a", "AXIS P3738-PLE"),
                ("b", "AXIS P3738-PLE"),
                ("c", "AXIS P3738-PLE"),
                ("d", "Hanwha XNO-8082R"),
                ("e", "Hanwha XNO-8082R"),
                ("f", "Advidia A-54-OD"),
                ("g", ""),
                ("h", ""),
                ("i", "WeirdCam 9000"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(csv_path, output_path, True, mongo_coll)

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        summary = {
            ws.cell(row=r, column=9).value: ws.cell(row=r, column=10).value
            for r in range(1, 9)
        }
        assert summary["Total models"] == 5
        assert summary["Total cameras"] == 9
        assert summary["Known compatible models"] == 2
        assert summary["Known compatible cameras"] == 5
        assert summary["Requires onsite testing models"] == 1
        assert summary["Requires onsite testing cameras"] == 1
        assert summary["Not compatible models"] == 2
        assert summary["Not compatible cameras"] == 3

        # Summary labels are bold.
        assert ws.cell(row=1, column=9).font.bold is True
        # Summary values are not.
        assert ws.cell(row=1, column=10).font.bold is False
