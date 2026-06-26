import csv
from unittest.mock import patch

import openpyxl
import pytest
from pymongo import MongoClient

from modules.camera_processing import MONGO_COLL, MONGO_URI
from modules.equivalents import _process_single_report

TEST_DB = "camdb_test"


@pytest.fixture
def mongo_client():
    client = MongoClient(MONGO_URI)
    client.drop_database(TEST_DB)
    yield client
    client.drop_database(TEST_DB)
    client.close()


@pytest.fixture
def mongo_coll(mongo_client):
    return mongo_client[TEST_DB][MONGO_COLL]


@pytest.fixture
def verkada_coll(mongo_client):
    return mongo_client[TEST_DB]["verkada"]


def _make_csv(rows, tmp_path):
    path = str(tmp_path / "test.csv")
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        for row in rows:
            writer.writerow(row)
    return path


class TestProcessSingleReport:
    def _setup_db(self, coll):
        coll.insert_one(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 2.0},
                "form_factor": "dome",
                "environment": "indoor",
                "lens_type": "fixed",
            }
        )
        coll.insert_one(
            {
                "manufacturer": "hanwha",
                "model": "XNO-8082R",
                "resolution": {"megapixels": 5.0},
                "form_factor": "bullet",
                "environment": "outdoor",
            }
        )

    def _setup_verkada(self, coll):
        coll.insert_one(
            {
                "manufacturer": "verkada",
                "model": "CD51",
                "resolution": {"megapixels": 2.0},
                "form_factor": "dome",
                "environment": "indoor",
                "latest": True,
                "datasheet": "https://docs.verkada.com/docs/video-security-cd51-datasheet.pdf",
            }
        )
        coll.insert_one(
            {
                "manufacturer": "verkada",
                "model": "CB51",
                "resolution": {"megapixels": 5.0},
                "form_factor": "bullet",
                "environment": "outdoor",
                "latest": True,
                "datasheet": "https://docs.verkada.com/docs/video-security-cb51-datasheet.pdf",
            }
        )

    def test_columns_and_verkada_equivalent(self, mongo_coll, verkada_coll, tmp_path):
        self._setup_db(mongo_coll)
        self._setup_verkada(verkada_coll)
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
            result = _process_single_report(
                csv_path, output_path, True, mongo_coll, mongo_coll.database.client
            )

        assert result is True

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        assert rows[0][:9] == (
            "Manufacturer",
            "Model",
            "Count",
            "Resolution",
            "Environment",
            "Form Factor",
            "Lens Type",
            "Verkada Equivalent",
            "Verkada Resolution",
        )
        by_model = {r[1]: r for r in rows[1:]}
        # Axis 2MP dome -> CD51
        assert by_model["P3738-PLE"][7] == "CD51"
        assert by_model["P3738-PLE"][8] == 2
        # Hanwha 5MP bullet -> CB51
        assert by_model["XNO-8082R"][7] == "CB51"
        assert by_model["XNO-8082R"][8] == 5

    def test_count_column(self, mongo_coll, verkada_coll, tmp_path):
        self._setup_db(mongo_coll)
        self._setup_verkada(verkada_coll)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("a", "AXIS P3738-PLE"),
                ("b", "AXIS P3738-PLE"),
                ("c", "AXIS P3738-PLE"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(
                csv_path, output_path, True, mongo_coll, mongo_coll.database.client
            )

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        assert rows[1][2] == 3  # count

    def test_no_verkada_equivalent_leaves_blank(
        self, mongo_coll, verkada_coll, tmp_path
    ):
        self._setup_db(mongo_coll)
        # No verkada cameras at all -> no equivalent found.
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(
                csv_path, output_path, True, mongo_coll, mongo_coll.database.client
            )

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        # Verkada equivalent (col 8) and resolution (col 9) are blank.
        assert rows[1][7] == "" or rows[1][7] is None
        assert rows[1][8] == "" or rows[1][8] is None

    def test_no_db_entry_still_in_report(
        self, mongo_coll, verkada_coll, tmp_path, capsys
    ):
        self._setup_verkada(verkada_coll)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front", "Axis UNK-MODEL"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(
                csv_path, output_path, True, mongo_coll, mongo_coll.database.client
            )

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        assert rows[1][1] == "UNK-MODEL"
        assert rows[1][3] == "NOT FOUND"  # resolution
        assert rows[1][5] == "NOT FOUND"  # form factor

        out = capsys.readouterr().out
        assert "No database entry found for:" in out

    def test_header_bold_and_font_size_and_autowidth(
        self, mongo_coll, verkada_coll, tmp_path
    ):
        self._setup_db(mongo_coll)
        self._setup_verkada(verkada_coll)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(
                csv_path, output_path, True, mongo_coll, mongo_coll.database.client
            )

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active

        header_cell = ws.cell(row=1, column=1)
        assert header_cell.font.bold is True
        assert header_cell.font.size == 16

        body_cell = ws.cell(row=2, column=1)
        assert body_cell.font.size == 16
        assert body_cell.font.bold is False

        from openpyxl.utils import get_column_letter

        for col_idx in range(1, ws.max_column + 1):
            letter = get_column_letter(col_idx)
            width = ws.column_dimensions[letter].width
            assert width is not None and width > 0

    def test_email_html_lists_unique_verkada_links(
        self, mongo_coll, verkada_coll, tmp_path
    ):
        self._setup_db(mongo_coll)
        self._setup_verkada(verkada_coll)
        # Two different axis models both resolve to the same Verkada dome (CD51),
        # plus a hanwha bullet (CB51) -> email.html should have 2 unique links.
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front", "AXIS P3738-PLE"),
                ("Side", "AXIS P3738-PLE"),
                ("Back", "Hanwha XNO-8082R"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(
                csv_path, output_path, True, mongo_coll, mongo_coll.database.client
            )

        email_path = tmp_path / "email.html"
        assert email_path.exists()
        html = email_path.read_text()

        # Unordered list containing exactly one entry per unique Verkada model.
        assert html.startswith("<ul>")
        assert html.rstrip().endswith("</ul>")
        assert html.count("<li>") == 2
        assert (
            '<a href="https://docs.verkada.com/docs/video-security-cd51-datasheet.pdf">CD51</a>'
            in html
        )
        assert (
            '<a href="https://docs.verkada.com/docs/video-security-cb51-datasheet.pdf">CB51</a>'
            in html
        )

    def test_email_html_plain_item_when_no_datasheet(
        self, mongo_coll, verkada_coll, tmp_path
    ):
        self._setup_db(mongo_coll)
        # Verkada camera with no datasheet field -> rendered as plain <li>.
        verkada_coll.insert_one(
            {
                "manufacturer": "verkada",
                "model": "CD51",
                "resolution": {"megapixels": 2.0},
                "form_factor": "dome",
                "environment": "indoor",
                "latest": True,
            }
        )
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_report(
                csv_path, output_path, True, mongo_coll, mongo_coll.database.client
            )

        html = (tmp_path / "email.html").read_text()
        assert "<li>CD51</li>" in html
        assert "<a " not in html
