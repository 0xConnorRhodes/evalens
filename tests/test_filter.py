from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
import pytest

from modules.couch import Database
from modules.filter import cmd_filter

TEST_DB = "camdb_test-filter"


@pytest.fixture
def filter_db():
    db = Database(TEST_DB)
    db.drop()
    yield db
    db.drop()


def _make_xlsx(rows, path):
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    wb.save(str(path))
    wb.close()
    return str(path)


def _run_filter(db, tmp_path, match):
    sheet = _make_xlsx(
        [
            ("Location", "Model"),
            ("Front", "AXIS P3738-PLE"),
            ("Back", "AXIS M3086-V"),
        ],
        tmp_path / "in.xlsx",
    )
    out_dir = tmp_path / "filtered"
    args = SimpleNamespace(
        match=match, spreadsheets=[sheet], out=str(out_dir), no_open=True
    )
    with (
        patch("modules.couch.third_party", return_value=db),
        patch("builtins.input", side_effect=["y", "2", "", "", "n"]),
    ):
        cmd_filter(args)
    return out_dir / "in.xlsx"


class TestFilterMatch:
    def test_match_keeps_only_matching_rows(self, filter_db, tmp_path):
        filter_db.save(
            {"manufacturer": "axis", "model": "P3738-PLE", "environment": "outdoor"}
        )
        filter_db.save(
            {"manufacturer": "axis", "model": "M3086-V", "environment": "indoor"}
        )

        out_path = _run_filter(filter_db, tmp_path, '{"environment": "outdoor"}')

        wb = openpyxl.load_workbook(out_path)
        rows = list(wb.active.iter_rows(values_only=True))
        assert len(rows) == 2  # header + one kept row
        assert rows[1][1] == "AXIS P3738-PLE"

    def test_invalid_selector_exits_1(self, filter_db, tmp_path, capsys):
        # DB must exist so the selector reaches server-side validation.
        filter_db.save({"manufacturer": "axis", "model": "P3738-PLE"})

        sheet = _make_xlsx(
            [("Location", "Model"), ("Front", "AXIS P3738-PLE")],
            tmp_path / "in.xlsx",
        )
        args = SimpleNamespace(
            match='{"model": {"$regex": "x", "$options": "i"}}',
            spreadsheets=[sheet],
            out=str(tmp_path / "filtered"),
            no_open=True,
        )
        with patch("modules.couch.third_party", return_value=filter_db):
            with pytest.raises(SystemExit) as exc:
                cmd_filter(args)
        assert exc.value.code == 1
        assert "invalid --match selector" in capsys.readouterr().out
