import csv
from argparse import Namespace
from unittest.mock import patch

import openpyxl
import pytest

from modules.ccq_report import (
    CCQ_OPTIONS,
    HCL,
    ONVIF_S,
    ONVIF_UNSPECIFIED,
    UNKNOWN,
    _process_single_ccq,
    ccq_compatibility,
    cmd_ccq_report,
)
from modules.couch import COUCH_COLL, CouchClient

TEST_DB = "camdb_test"

# Separate manufacturer (col 1) / model (col 2) columns, no IP/MAC, per-camera.
SEPARATE_INPUTS = ["n", "1", "2", "", "", "n"]


@pytest.fixture
def couch_coll():
    client = CouchClient()
    client.drop_database(TEST_DB)
    coll = client[TEST_DB][COUCH_COLL]
    yield coll
    client.drop_database(TEST_DB)
    client.close()


@pytest.fixture(autouse=True)
def _tmp_cwd(tmp_path, monkeypatch):
    # prompt_columns saves camdb.toml to cwd; keep it out of the repo.
    monkeypatch.chdir(tmp_path)


def _make_csv(rows, tmp_path):
    path = str(tmp_path / "inventory.csv")
    with open(path, "w", newline="") as f:
        csv.writer(f).writerows(rows)
    return path


def _setup_db(coll):
    coll.insert_one(
        {
            "manufacturer": "axis",
            "model": "P3738-PLE",
            "verkada_hcl": {"listed": True},
            "onvif": {"status": "supported", "profiles": ["S"]},
            "datasheet": "https://example.com/p3738.pdf",
        }
    )
    coll.insert_one(
        {
            "manufacturer": "hanwha",
            "model": "XNO-8082R",
            "onvif": {"status": "supported", "profiles": ["S", "T"]},
            "verkada_hcl": {"listed": False},
            "datasheet": ["https://example.com/xno.pdf", "https://example.com/other.pdf"],
        }
    )
    coll.insert_one(
        {
            "manufacturer": "advidia",
            "model": "A-54-V2",
            "onvif": {"status": "unspecified"},
        }
    )
    coll.insert_one(
        {
            "manufacturer": "axis",
            "model": "M1234",
            "rtsp": {"supported": True},
        }
    )


INVENTORY = [
    ("Manufacturer", "Model", "Count"),
    ("Axis", "P3738-PLE", "5"),
    ("Hanwha", "XNO-8082R", "3"),
    ("Axis", "P3738-PLE", "2"),
    ("Advidia", "A-54-V2", "1"),
    ("Axis", "M1234", "4"),
    ("Axis", "NOPE-999", "6"),
    ("Acme Cams", "X1", "2"),
    ("", "", "9"),
]


class TestCcqCompatibility:
    def test_hcl_wins(self):
        doc = {"verkada_hcl": {"listed": True}, "onvif": {"status": "supported", "profiles": ["S"]}}
        assert ccq_compatibility(doc) == HCL

    def test_onvif_s(self):
        assert ccq_compatibility({"onvif": {"status": "supported", "profiles": ["S"]}}) == ONVIF_S

    def test_onvif_without_s_is_unknown(self):
        assert ccq_compatibility({"onvif": {"status": "supported", "profiles": ["G"]}}) == UNKNOWN

    def test_onvif_unspecified(self):
        assert ccq_compatibility({"onvif": {"status": "unspecified"}}) == ONVIF_UNSPECIFIED

    def test_rtsp_only_is_unknown(self):
        assert ccq_compatibility({"rtsp": {"supported": True}}) == UNKNOWN

    def test_missing_doc_is_unknown(self):
        assert ccq_compatibility(None) == UNKNOWN
        assert ccq_compatibility({}) == UNKNOWN

    def test_all_values_are_form_options(self):
        assert set(CCQ_OPTIONS) >= {HCL, ONVIF_S, ONVIF_UNSPECIFIED, UNKNOWN}


class TestCcqReport:
    def _run(self, coll, tmp_path, count_method="column", count_column=3):
        csv_path = _make_csv(INVENTORY, tmp_path)
        out = str(tmp_path / "ccq.xlsx")
        with patch("builtins.input", side_effect=SEPARATE_INPUTS):
            assert _process_single_ccq(
                csv_path, out, True, coll,
                count_method=count_method, count_column=count_column,
            )
        return openpyxl.load_workbook(out).active

    def test_layout_matches_form(self, couch_coll, tmp_path):
        _setup_db(couch_coll)
        ws = self._run(couch_coll, tmp_path)
        header = [c.value for c in ws[1]]
        assert header == [
            "Manufacturer", "Model", None, "Compatibility",
            "Firmware", None, "Count", "Additional Notes",
        ]
        merged = {str(r) for r in ws.merged_cells.ranges}
        for r in range(1, ws.max_row + 1):
            assert f"B{r}:C{r}" in merged
            assert f"E{r}:F{r}" in merged
        assert ws["A1"].font.bold

    def test_rows_counts_compat_and_datasheet(self, couch_coll, tmp_path):
        _setup_db(couch_coll)
        ws = self._run(couch_coll, tmp_path)
        rows = {r[1]: r for r in ws.iter_rows(min_row=2, values_only=True)}

        p = rows["P3738-PLE"]
        assert p[0] == "Axis"
        assert p[3] == HCL
        assert p[6] == 7  # 5 + 2 summed from count column
        assert p[7] == "https://example.com/p3738.pdf"

        x = rows["XNO-8082R"]
        assert (x[0], x[3], x[6], x[7]) == ("Hanwha", ONVIF_S, 3, "https://example.com/xno.pdf")

        assert rows["A-54-V2"][3] == ONVIF_UNSPECIFIED
        assert rows["M1234"][3] == UNKNOWN
        assert rows["NOPE-999"][3] == UNKNOWN  # no DB entry
        assert rows["NOPE-999"][7] is None

        # Unrecognized manufacturer keeps its raw mfr/model and count.
        assert rows["X1"][0] == "Acme Cams"
        assert (rows["X1"][3], rows["X1"][6]) == (UNKNOWN, 2)

        # Blank rows aggregate with summed count.
        assert (rows["BLANK"][3], rows["BLANK"][6]) == (UNKNOWN, 9)

        total = sum(r[6] for r in ws.iter_rows(min_row=2, values_only=True))
        assert total == sum(int(r[2]) for r in INVENTORY[1:])

    def test_sorted_by_count_desc_for_db_rows(self, couch_coll, tmp_path):
        _setup_db(couch_coll)
        ws = self._run(couch_coll, tmp_path)
        models = [r[1] for r in ws.iter_rows(min_row=2, values_only=True)]
        assert models[0] == "P3738-PLE"

    def test_datasheet_hyperlink_and_dropdown(self, couch_coll, tmp_path):
        _setup_db(couch_coll)
        ws = self._run(couch_coll, tmp_path)
        linked = [r for r in ws.iter_rows(min_row=2) if r[7].value]
        assert linked and all(r[7].hyperlink.target == r[7].value for r in linked)
        dvs = ws.data_validations.dataValidation
        assert len(dvs) == 1
        assert str(dvs[0].sqref) == f"D2:D{ws.max_row}"
        for option in CCQ_OPTIONS:
            assert option in dvs[0].formula1

    def test_count_by_rows(self, couch_coll, tmp_path):
        _setup_db(couch_coll)
        ws = self._run(couch_coll, tmp_path, count_method="rows", count_column=None)
        rows = {r[1]: r for r in ws.iter_rows(min_row=2, values_only=True)}
        assert rows["P3738-PLE"][6] == 2
        assert rows["BLANK"][6] == 1

    def test_cmd_entrypoint(self, couch_coll, tmp_path):
        _setup_db(couch_coll)
        csv_path = _make_csv(INVENTORY, tmp_path)
        out = str(tmp_path / "cmd.xlsx")
        args = Namespace(
            input_path=csv_path, output=out, no_open=True,
            count_method="column", count_column=3,
        )
        with patch("builtins.input", side_effect=SEPARATE_INPUTS):
            cmd_ccq_report(args, coll=couch_coll)
        ws = openpyxl.load_workbook(out).active
        assert ws.max_row == 1 + 7  # header + 5 db models + 1 unmatched + BLANK

    def test_missing_input_file_exits(self, tmp_path):
        args = Namespace(
            input_path=str(tmp_path / "nope.csv"), output=None, no_open=True,
            count_method=None, count_column=None,
        )
        with pytest.raises(SystemExit):
            cmd_ccq_report(args, coll=object())
