import os
import tempfile
import tomllib
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest

from modules.bom import MISSING_SENTINEL, _process_single_bom
from modules.camera_processing import extract_cameras


@pytest.fixture(autouse=True)
def _tmp_cwd(tmp_path, monkeypatch):
    # prompt_columns/resolve_count_method save camdb.toml to cwd; keep it
    # out of the repo and start every test with a clean cache.
    monkeypatch.chdir(tmp_path)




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
    def _setup_db(self, db):
        db.save(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 2.0},
                "form_factor": "dome",
                "environment": "indoor",
                "channel": {"count": 1, "status": "inferred"},
            }
        )

    def test_missing_arg_adds_sentinel_to_output(
        self, couch_db, verkada_db, tmp_path
    ):
        self._setup_db(couch_db)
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

        with patch("builtins.input", side_effect=["y", "2", "", "", "n", "rows"]):
            result = _process_single_bom(
                csv_path,
                output_path,
                None,  # rrman
                None,  # encoder
                2.0,  # missing
                True,  # no_open
                couch_db,
                verkada_db,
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
        self, couch_db, verkada_db, tmp_path, capsys
    ):
        self._setup_db(couch_db)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front 10.0.0.1", "AXIS P3738-PLE"),
                ("Back 10.0.0.2", ""),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n", "rows"]):
            _process_single_bom(
                csv_path,
                output_path,
                None,
                None,
                None,  # no missing arg
                True,
                couch_db,
                verkada_db,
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
        self, couch_db, verkada_db, tmp_path
    ):
        self._setup_db(couch_db)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Back 10.0.0.2", ""),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n", "rows"]):
            _process_single_bom(
                csv_path,
                output_path,
                None,
                None,
                4.0,  # missing = 4 MP
                True,
                couch_db,
                verkada_db,
            )

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        missing_row = next(r for r in rows if r[0] == "unknown")
        assert missing_row[3] == 4  # resolution = 4 MP


class TestChannelCount:
    def _setup_db(self, db):
        db.save(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 8.0},
                # form factor deliberately does not mention lens count — the
                # stream count must come from channel.count, not this string
                "form_factor": "multi-sensor dome",
                "environment": "outdoor",
                "channel": {"count": 4, "status": "inferred"},
                "datasheet": "https://example.com/p3738.pdf",
            }
        )
        db.save(
            {
                "manufacturer": "axis",
                "model": "M3086-V",
                "resolution": {"megapixels": 2.0},
                "form_factor": "dome",
                "environment": "indoor",
                "channel": {"count": 1, "status": "inferred"},
            }
        )

    def _make_input(self, tmp_path):
        return _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front 10.0.0.1", "AXIS P3738-PLE"),
                ("Back 10.0.0.2", "AXIS P3738-PLE"),
                ("Lobby 10.0.0.3", "AXIS M3086-V"),
            ],
            tmp_path,
        )

    def test_stream_count_from_channel_attr(self, couch_db, verkada_db, tmp_path):
        self._setup_db(couch_db)
        csv_path = self._make_input(tmp_path)
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n", "rows"]):
            result = _process_single_bom(
                csv_path, output_path, None, None, None, True,
                couch_db, verkada_db, count_method="rows",
            )

        assert result is True
        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        assert rows[0][6] == "Stream Count"
        assert rows[0][9] == "Datasheet"

        by_model = {r[1]: r for r in rows[1:] if r[0]}
        p3738 = by_model["P3738-PLE"]
        assert p3738[2] == 2  # two rows counted
        assert p3738[6] == 4  # channel.count, not form-factor parsing
        assert p3738[8] == 8  # total streams = 2 * 4
        assert p3738[9] == "https://example.com/p3738.pdf"

        m3086 = by_model["M3086-V"]
        assert m3086[6] == 1
        assert m3086[8] == 1
        assert not m3086[9]  # no datasheet stored

    def test_datasheet_cell_is_hyperlink(self, couch_db, verkada_db, tmp_path):
        self._setup_db(couch_db)
        csv_path = self._make_input(tmp_path)
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n", "rows"]):
            _process_single_bom(
                csv_path, output_path, None, None, None, True,
                couch_db, verkada_db, count_method="rows",
            )

        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        by_model = {r[1]: r for r in ws.iter_rows(values_only=True) if r[0]}
        row_idx = next(
            i for i, r in enumerate(ws.iter_rows(values_only=True), start=1)
            if r[1] == "P3738-PLE"
        )
        cell = ws.cell(row=row_idx, column=10)
        assert cell.hyperlink is not None
        assert cell.hyperlink.target == "https://example.com/p3738.pdf"

    def test_missing_channel_count_errors(
        self, couch_db, verkada_db, tmp_path, capsys
    ):
        couch_db.save(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 2.0},
                "form_factor": "dome",
                # no channel attribute
            }
        )
        csv_path = self._make_input(tmp_path)
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n", "rows"]):
            result = _process_single_bom(
                csv_path, output_path, None, None, None, True,
                couch_db, verkada_db, count_method="rows",
            )

        assert result is False
        out = capsys.readouterr().out
        assert "channel count unavailable" in out
        assert "missing channel.count" in out
        assert not os.path.exists(output_path)

    def test_no_db_entry_errors(self, couch_db, verkada_db, tmp_path, capsys):
        self._setup_db(couch_db)
        csv_path = _make_csv(
            [
                ("Camera Name / IP", "Model Name"),
                ("Front 10.0.0.1", "AXIS Q9999-ZZ"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n", "rows"]):
            result = _process_single_bom(
                csv_path, output_path, None, None, None, True,
                couch_db, verkada_db, count_method="rows",
            )

        assert result is False
        out = capsys.readouterr().out
        assert "not found in database" in out
        assert not os.path.exists(output_path)


class TestCountColumn:
    def _setup_db(self, db):
        for model, ff in [("WV-S2231L", "dome"), ("WV-S2531LN", "bullet")]:
            db.save(
                {
                    "manufacturer": "panasonic",
                    "model": model,
                    "resolution": {"megapixels": 2.0},
                    "form_factor": ff,
                    "environment": "indoor",
                    "channel": {"count": 1, "status": "inferred"},
                    "datasheet": f"https://example.com/{model}.pdf",
                }
            )

    def _make_input(self, tmp_path):
        # Same model appears on multiple rows with different counts; the
        # counts must be summed, not overwritten or counted as rows.
        return _make_csv(
            [
                ("Campus", "Manufacturer", "Model", "Count"),
                ("Admin", "Panasonic", "WV-S2231L", "10"),
                ("Admin", "Panasonic", "WV-S2231L", "5"),
                ("HS-1", "Panasonic", "WV-S2531LN", "7"),
            ],
            tmp_path,
        )

    def test_column_counts_summed(self, couch_db, verkada_db, tmp_path):
        self._setup_db(couch_db)
        csv_path = self._make_input(tmp_path)
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n", "rows"]):
            result = _process_single_bom(
                csv_path, output_path, None, None, None, True,
                couch_db, verkada_db,
                count_method="column", count_column=4,
            )

        assert result is True
        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        by_model = {r[1]: r for r in rows[1:] if r[0]}
        assert by_model["WV-S2231L"][2] == 15  # 10 + 5
        assert by_model["WV-S2531LN"][2] == 7

    def test_column_prompt_selects_count_column(
        self, couch_db, verkada_db, tmp_path
    ):
        self._setup_db(couch_db)
        csv_path = self._make_input(tmp_path)
        output_path = str(tmp_path / "out.xlsx")

        # prompt_columns: n/2/3/""/""/n, then method prompt (2 = column),
        # then count column prompt: 4
        with patch(
            "builtins.input", side_effect=["n", "2", "3", "", "", "n", "2", "4"]
        ):
            result = _process_single_bom(
                csv_path, output_path, None, None, None, True,
                couch_db, verkada_db,
            )

        assert result is True
        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        by_model = {r[1]: r for r in rows[1:] if r[0]}
        assert by_model["WV-S2231L"][2] == 15

    def test_count_method_answer_is_cached(
        self, couch_db, verkada_db, tmp_path
    ):
        self._setup_db(couch_db)
        csv_path = self._make_input(tmp_path)
        output_path = str(tmp_path / "out.xlsx")

        # First run: full prompt, answer 2 then column 4
        with patch(
            "builtins.input", side_effect=["n", "2", "3", "", "", "n", "2", "4"]
        ):
            result = _process_single_bom(
                csv_path, output_path, None, None, None, True,
                couch_db, verkada_db,
            )
        assert result is True

        saved = tomllib.loads((tmp_path / "camdb.toml").read_text())
        assert saved["count_method"] == {"method": "column", "count_column": 4}

        # Second run: no inputs left, must use the cached answer
        with patch("builtins.input", side_effect=[]):
            output_path2 = str(tmp_path / "out2.xlsx")
            result = _process_single_bom(
                csv_path, output_path2, None, None, None, True,
                couch_db, verkada_db,
            )
        assert result is True
        wb = openpyxl.load_workbook(output_path2)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        by_model = {r[1]: r for r in rows[1:] if r[0]}
        assert by_model["WV-S2231L"][2] == 15

    def test_rows_answer_is_cached(self, couch_db, verkada_db, tmp_path):
        self._setup_db(couch_db)
        csv_path = self._make_input(tmp_path)
        output_path = str(tmp_path / "out.xlsx")

        with patch(
            "builtins.input", side_effect=["n", "2", "3", "", "", "n", "1"]
        ):
            result = _process_single_bom(
                csv_path, output_path, None, None, None, True,
                couch_db, verkada_db,
            )
        assert result is True

        saved = tomllib.loads((tmp_path / "camdb.toml").read_text())
        assert saved["count_method"] == {"method": "rows"}

        with patch("builtins.input", side_effect=[]):
            output_path2 = str(tmp_path / "out2.xlsx")
            result = _process_single_bom(
                csv_path, output_path2, None, None, None, True,
                couch_db, verkada_db,
            )
        assert result is True
        wb = openpyxl.load_workbook(output_path2)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        by_model = {r[1]: r for r in rows[1:] if r[0]}
        # rows mode: 2 rows for WV-S2231L, not 15
        assert by_model["WV-S2231L"][2] == 2

    def test_method_prompt_reasks_on_bad_answer(
        self, couch_db, verkada_db, tmp_path
    ):
        self._setup_db(couch_db)
        csv_path = self._make_input(tmp_path)
        output_path = str(tmp_path / "out.xlsx")

        with patch(
            "builtins.input",
            side_effect=["n", "2", "3", "", "", "n", "banana", "1"],
        ):
            result = _process_single_bom(
                csv_path, output_path, None, None, None, True,
                couch_db, verkada_db,
            )

        assert result is True
        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        by_model = {r[1]: r for r in rows[1:] if r[0]}
        # rows mode: 2 rows for WV-S2231L, not 15
        assert by_model["WV-S2231L"][2] == 2

    def test_invalid_count_value_exits(self, couch_db, verkada_db, tmp_path):
        self._setup_db(couch_db)
        csv_path = _make_csv(
            [
                ("Campus", "Manufacturer", "Model", "Count"),
                ("Admin", "Panasonic", "WV-S2231L", "lots"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n"]):
            with pytest.raises(SystemExit):
                _process_single_bom(
                    csv_path, output_path, None, None, None, True,
                    couch_db, verkada_db,
                    count_method="column", count_column=4,
                )

    def test_empty_count_value_exits(self, couch_db, verkada_db, tmp_path):
        self._setup_db(couch_db)
        csv_path = _make_csv(
            [
                ("Campus", "Manufacturer", "Model", "Count"),
                ("Admin", "Panasonic", "WV-S2231L", ""),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n"]):
            with pytest.raises(SystemExit):
                _process_single_bom(
                    csv_path, output_path, None, None, None, True,
                    couch_db, verkada_db,
                    count_method="column", count_column=4,
                )

    def test_out_of_range_count_column_exits(
        self, couch_db, verkada_db, tmp_path
    ):
        self._setup_db(couch_db)
        csv_path = self._make_input(tmp_path)
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n"]):
            with pytest.raises(SystemExit):
                _process_single_bom(
                    csv_path, output_path, None, None, None, True,
                    couch_db, verkada_db,
                    count_method="column", count_column=9,
                )

    def test_missing_rows_sum_count_column(
        self, couch_db, verkada_db, tmp_path
    ):
        self._setup_db(couch_db)
        csv_path = _make_csv(
            [
                ("Campus", "Manufacturer", "Model", "Count"),
                ("Admin", "Panasonic", "WV-S2231L", "10"),
                ("Admin", "", "", "3"),
                ("Admin", "", "", "2"),
            ],
            tmp_path,
        )
        output_path = str(tmp_path / "out.xlsx")

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n"]):
            result = _process_single_bom(
                csv_path, output_path, None, None, 2.0, True,
                couch_db, verkada_db,
                count_method="column", count_column=4,
            )

        assert result is True
        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        missing_row = next(r for r in rows if r[0] == "unknown")
        assert missing_row[2] == 5  # 3 + 2
        assert missing_row[6] == 1  # sentinel channel count
        assert missing_row[8] == 5  # total streams
