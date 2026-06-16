import os
import tempfile
from unittest.mock import patch

import openpyxl
import pytest
from pymongo import MongoClient

from modules.bom import MISSING_SENTINEL, _process_single_bom
from modules.camera_processing import MONGO_COLL, MONGO_DB, MONGO_URI, extract_cameras

TEST_DB = "camdb_test"


@pytest.fixture
def mongo_coll():
    client = MongoClient(MONGO_URI)
    client.drop_database(TEST_DB)
    coll = client[TEST_DB][MONGO_COLL]
    yield coll
    client.drop_database(TEST_DB)
    client.close()


@pytest.fixture
def mongo_client():
    client = MongoClient(MONGO_URI)
    yield client
    client.close()


def _make_csv(rows, tmp_path):
    path = str(tmp_path / "test.csv")
    with open(path, "w", newline="") as f:
        import csv

        writer = csv.writer(f)
        for row in rows:
            writer.writerow(row)
    return path


class TestExtractCamerasMissing:
    def test_missing_not_tracked_by_default(self):
        rows = [
            ("Front", "AXIS P3738-PLE"),
            ("Back", ""),
        ]
        cameras, unmatched, _ = extract_cameras(rows, mfr_col=1, model_col=None)
        assert len(cameras) == 1
        assert unmatched == []

    def test_tracks_missing_combined_column(self):
        rows = [
            ("Front", "AXIS P3738-PLE"),
            ("Back", ""),
            ("Side", ""),
        ]
        missing = []
        cameras, unmatched, _ = extract_cameras(
            rows, mfr_col=1, model_col=None, missing=missing
        )
        assert len(cameras) == 1
        assert len(missing) == 2
        assert missing[0]["label"] == "Back"
        assert missing[1]["label"] == "Side"

    def test_tracks_missing_separate_columns(self):
        rows = [
            ("Front", "Axis", "P3738-PLE"),
            ("Back", "", ""),
            ("Side", "Axis", ""),
        ]
        missing = []
        cameras, unmatched, _ = extract_cameras(
            rows, mfr_col=1, model_col=2, missing=missing
        )
        assert len(cameras) == 1
        assert len(missing) == 2
        labels = [m["label"] for m in missing]
        assert "Back" in labels
        assert "Side" in labels

    def test_missing_label_falls_back_to_unknown(self):
        rows = [
            ("Front", "AXIS P3738-PLE"),
            ("", ""),
        ]
        missing = []
        extract_cameras(rows, mfr_col=1, model_col=None, missing=missing)
        assert len(missing) == 1
        assert missing[0]["label"] == "(unknown)"

    def test_missing_row_number(self):
        rows = [
            ("Front", "AXIS P3738-PLE"),
            ("Back", ""),
        ]
        missing = []
        extract_cameras(rows, mfr_col=1, model_col=None, missing=missing)
        # Row numbering accounts for header (idx + 2)
        assert missing[0]["row"] == 3

    def test_missing_filepath_recorded(self):
        rows = [
            ("Front", "AXIS P3738-PLE"),
            ("Back", ""),
        ]
        missing = []
        extract_cameras(
            rows, mfr_col=1, model_col=None, filepath="site.csv", missing=missing
        )
        assert missing[0]["file"] == "site.csv"

    def test_no_missing_returns_empty_list(self):
        rows = [
            ("Front", "AXIS P3738-PLE"),
            ("Back", "Hanwha XNO-8082R"),
        ]
        missing = []
        extract_cameras(rows, mfr_col=1, model_col=None, missing=missing)
        assert missing == []


class TestProcessSingleBomMissing:
    def _setup_db(self, coll):
        coll.insert_one(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 2.0},
                "form_factor": "dome",
                "environment": "indoor",
            }
        )

    def test_missing_arg_adds_sentinel_to_output(
        self, mongo_coll, mongo_client, tmp_path
    ):
        self._setup_db(mongo_coll)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front 10.0.0.1", "AXIS P3738-PLE"),
                ("Back 10.0.0.2", ""),
                ("Side 10.0.0.3", ""),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            result = _process_single_bom(
                csv_path,
                output_path,
                None,  # rrman
                None,  # encoder
                2.0,  # missing
                True,  # no_open
                mongo_coll,
                mongo_client,
            )

        assert result is True

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        manufacturers = [r[0] for r in rows[1:] if r[0]]
        assert "unknown" in manufacturers

        missing_row = next(r for r in rows if r[0] == "unknown")
        assert missing_row[1] == "(missing model info)"
        assert missing_row[2] == 2  # count
        assert missing_row[3] == 2  # resolution = 2 MP

    def test_no_missing_arg_skips_missing_cameras(
        self, mongo_coll, mongo_client, tmp_path, capsys
    ):
        self._setup_db(mongo_coll)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front 10.0.0.1", "AXIS P3738-PLE"),
                ("Back 10.0.0.2", ""),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_bom(
                csv_path,
                output_path,
                None,
                None,
                None,  # no missing arg
                True,
                mongo_coll,
                mongo_client,
            )

        output = capsys.readouterr().out
        assert "1 camera(s) with missing model info" in output
        assert "--missing" in output

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        manufacturers = [r[0] for r in rows[1:] if r[0]]
        assert "unknown" not in manufacturers

    def test_missing_arg_resolution_applied(
        self, mongo_coll, mongo_client, tmp_path
    ):
        self._setup_db(mongo_coll)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Back 10.0.0.2", ""),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            _process_single_bom(
                csv_path,
                output_path,
                None,
                None,
                4.0,  # missing = 4 MP
                True,
                mongo_coll,
                mongo_client,
            )

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        missing_row = next(r for r in rows if r[0] == "unknown")
        assert missing_row[3] == 4  # resolution = 4 MP
