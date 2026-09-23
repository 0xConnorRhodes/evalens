import os
import tempfile
from unittest.mock import patch

import openpyxl
import pytest

from modules.couch import COUCH_COLL, COUCH_DB, CouchClient
from modules.camera_processing import (
    detect_description_phrases,
    display_table,
    load_descriptions_config,
    load_generic_names_config,
    load_manufacturer_config,
    match_manufacturer,
    strip_description,
)
from modules.research import cmd_research

TEST_DB = "camdb_test"
TEST_COLLECTION = "cameras_test"


@pytest.fixture
def config():
    return load_manufacturer_config()


@pytest.fixture
def couch_coll():
    client = CouchClient()
    client.drop_database(TEST_DB)
    coll = client[TEST_DB][TEST_COLLECTION]
    yield coll
    client.drop_database(TEST_DB)
    client.close()


def _make_spreadsheet(rows, tmp_path=None):
    if tmp_path is None:
        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
    else:
        path = str(tmp_path)
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    wb.save(path)
    wb.close()
    return path


def _make_args(spreadsheet, spec="resolution", manufacturer=None, clear=False, dry_run=False):
    class Args:
        pass

    args = Args()
    args.spreadsheets = [spreadsheet] if spreadsheet else []
    args.spec = spec
    args.dry_run = dry_run
    args.manufacturer = manufacturer
    args.clear = clear
    return args


class TestLoadManufacturerConfig:
    def test_returns_dict(self, config):
        assert isinstance(config, dict)

    def test_has_expected_manufacturers(self, config):
        expected = [
            "panasonic",
            "axis",
            "hanwha",
            "sony",
            "vivotek",
            "bosch",
            "advidia",
            "2n",
            "aiphone",
            "arecont",
            "avigilon",
            "triton",
        ]
        for mfr in expected:
            assert mfr in config
            assert "name" in config[mfr]


class TestMatchManufacturer:
    def test_exact_match_lowercase(self, config):
        key, model = match_manufacturer("axis P3738-PLE", config)
        assert key == "axis"
        assert model == "P3738-PLE"

    def test_uppercase_input(self, config):
        key, model = match_manufacturer("AXIS P3738-PLE", config)
        assert key == "axis"
        assert model == "P3738-PLE"

    def test_alternate_name(self, config):
        key, model = match_manufacturer("Wisenet XNF-9010RV", config)
        assert key == "hanwha"
        assert model == "XNF-9010RV"

    def test_alternate_name_ipro(self, config):
        key, model = match_manufacturer("i-PRO WV-X6531", config)
        assert key == "panasonic"
        assert model == "WV-X6531"

    def test_alternate_name_capitalized(self, config):
        key, model = match_manufacturer("Axis M3216-LVE", config)
        assert key == "axis"
        assert model == "M3216-LVE"

    def test_unknown_manufacturer(self, config):
        key, model = match_manufacturer("UnknownCorp XYZ-123", config)
        assert key is None
        assert model == "UnknownCorp XYZ-123"

    def test_empty_string(self, config):
        key, model = match_manufacturer("", config)
        assert key is None

    def test_whitespace_only(self, config):
        key, model = match_manufacturer("   ", config)
        assert key is None

    def test_manufacturer_only_no_model(self, config):
        key, model = match_manufacturer("axis", config)
        assert key == "axis"
        assert model == ""

    def test_leading_whitespace(self, config):
        key, model = match_manufacturer("  hanwha XNO-8082R", config)
        assert key == "hanwha"
        assert model == "XNO-8082R"

    def test_longest_match_wins(self, config):
        key, model = match_manufacturer("i-PRO/panasonic WV-X6531", config)
        assert key == "panasonic"

    def test_arecont_vision(self, config):
        key, model = match_manufacturer("Arecont Vision AV20175DN", config)
        assert key == "arecont"
        assert model == "AV20175DN"


class TestDisplayTable:
    def test_outputs_headers_and_rows(self, capsys):
        headers = ["Name", "Model"]
        rows = [
            ("Cam 1", "AXIS P3738"),
            ("Cam 2", "Hanwha XNF"),
        ]
        display_table(headers, rows, n=10)
        output = capsys.readouterr().out
        assert "Name" in output
        assert "Model" in output
        assert "Cam 1" in output
        assert "AXIS P3738" in output

    def test_respects_n_limit(self, capsys):
        headers = ["Col"]
        rows = [(f"row{i}",) for i in range(20)]
        display_table(headers, rows, n=5)
        output = capsys.readouterr().out
        assert "row0" in output
        assert "row4" in output
        assert "row5" not in output


class TestCmdResearchCombinedColumn:
    def test_adds_new_cameras(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "Hanwha XNO-8082R"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        doc1 = couch_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert doc1 is not None
        assert doc1["status"] == "research"

        doc2 = couch_coll.find_one({"manufacturer": "hanwha", "model": "XNO-8082R"})
        assert doc2 is not None
        assert doc2["status"] == "research"

    def test_deduplicates_same_camera(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "AXIS P3738-PLE"),
                ("Side", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        count = couch_coll.count_documents(
            {"manufacturer": "axis", "model": "P3738-PLE"}
        )
        assert count == 1

    def test_skips_empty_rows(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("", ""),
                (None, None),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        assert couch_coll.count_documents({}) == 1

    def test_reports_existing_with_spec(self, couch_coll, tmp_path, capsys):
        couch_coll.insert_one(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 2.0},
            }
        )

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="resolution")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "1 cameras already have 'resolution'" in output
        assert couch_coll.count_documents({"status": "research"}) == 0

    def test_reports_existing_missing_spec(self, couch_coll, tmp_path, capsys):
        couch_coll.insert_one(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
            }
        )

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="resolution")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "1 cameras exist but lack 'resolution'" in output
        assert "1 cameras marked with status='research'" in output
        doc = couch_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert doc["status"] == "research"

    def test_reports_existing_with_null_spec(self, couch_coll, tmp_path, capsys):
        couch_coll.insert_one(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": None,
            }
        )

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="resolution")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "1 cameras exist but lack 'resolution'" in output
        assert "1 cameras marked with status='research'" in output
        doc = couch_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert doc["status"] == "research"

    def test_exits_on_unmatched_manufacturer(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "FoobarCorp XYZ-999"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            with pytest.raises(SystemExit):
                cmd_research(args, coll=couch_coll)

        assert couch_coll.count_documents({}) == 0

    def test_mixed_scenario(self, couch_coll, tmp_path, capsys):
        couch_coll.insert_one(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 2.0},
            }
        )
        couch_coll.insert_one(
            {
                "manufacturer": "hanwha",
                "model": "XNO-8082R",
            }
        )

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "Hanwha XNO-8082R"),
                ("Side", "Bosch FLEXIDOME 5100i"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="resolution")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "1 cameras already have 'resolution'" in output
        assert "1 cameras exist but lack 'resolution'" in output
        assert "1 cameras not in database" in output
        assert "2 cameras marked with status='research'" in output

        doc = couch_coll.find_one({"manufacturer": "bosch", "model": "FLEXIDOME 5100i"})
        assert doc is not None
        assert doc["status"] == "research"

        doc_hanwha = couch_coll.find_one(
            {"manufacturer": "hanwha", "model": "XNO-8082R"}
        )
        assert doc_hanwha["status"] == "research"

    def test_does_not_modify_production(self, couch_coll, tmp_path):
        client = CouchClient()
        prod_coll = client[COUCH_DB][COUCH_COLL]
        prod_count_before = prod_coll.estimated_document_count()

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "Axis M3216-LVE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        prod_count_after = prod_coll.estimated_document_count()
        client.close()
        assert prod_count_before == prod_count_after


class TestCmdResearchSeparateColumns:
    def test_separate_columns(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Manufacturer", "Model"),
                ("Front", "Axis", "P3738-PLE"),
                ("Back", "Hanwha", "XNO-8082R"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        assert couch_coll.count_documents({"manufacturer": "axis"}) == 1
        assert couch_coll.count_documents({"manufacturer": "hanwha"}) == 1

    def test_separate_columns_unmatched_mfr(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Manufacturer", "Model"),
                ("Front", "FoobarCorp", "XYZ-999"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n"]):
            with pytest.raises(SystemExit):
                cmd_research(args, coll=couch_coll)

        assert couch_coll.count_documents({}) == 0


class TestCmdResearchEdgeCases:
    def test_empty_spreadsheet(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet([], tmp_path / "test.xlsx")
        args = _make_args(sheet_path)

        with pytest.raises(SystemExit):
            cmd_research(args, coll=couch_coll)

    def test_headers_only_no_data(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [("Location", "Camera Make/Model")],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        assert couch_coll.count_documents({}) == 0


class TestLoadDescriptionsConfig:
    def test_returns_list(self):
        descriptions = load_descriptions_config()
        assert isinstance(descriptions, list)
        assert len(descriptions) > 0

    def test_contains_expected_entries(self):
        descriptions = load_descriptions_config()
        assert "Camera" in descriptions
        assert "Network Camera" in descriptions
        assert "Dome Camera" in descriptions


class TestDetectDescriptionPhrases:
    @pytest.fixture
    def descriptions(self):
        return load_descriptions_config()

    def test_detects_suffix(self, descriptions):
        found = detect_description_phrases(["P3738-PLE Dome Camera"], descriptions)
        assert "Dome Camera" in found

    def test_detects_multiple_phrases(self, descriptions):
        found = detect_description_phrases(
            ["P3738-PLE Dome Camera", "XNO-8082R Network Camera"], descriptions
        )
        assert "Dome Camera" in found
        assert "Network Camera" in found

    def test_case_insensitive(self, descriptions):
        found = detect_description_phrases(["P3738-PLE dome camera"], descriptions)
        assert "Dome Camera" in found

    def test_no_match(self, descriptions):
        found = detect_description_phrases(["P3738-PLE"], descriptions)
        assert len(found) == 0

    def test_longest_match_wins(self, descriptions):
        found = detect_description_phrases(
            ["Q6135-LE Fixed Dome Network Camera"], descriptions
        )
        assert "Fixed Dome Network Camera" in found
        assert "Camera" not in found

    def test_empty_texts(self, descriptions):
        found = detect_description_phrases([], descriptions)
        assert len(found) == 0


class TestStripDescription:
    @pytest.fixture
    def descriptions(self):
        return load_descriptions_config()

    def test_strips_suffix(self, descriptions):
        assert strip_description("P3738-PLE Dome Camera", descriptions) == "P3738-PLE"

    def test_strips_network_camera(self, descriptions):
        assert (
            strip_description("XNO-8082R Network Camera", descriptions) == "XNO-8082R"
        )

    def test_case_insensitive(self, descriptions):
        assert strip_description("P3738-PLE dome camera", descriptions) == "P3738-PLE"

    def test_longest_match(self, descriptions):
        assert (
            strip_description("Q6135-LE Fixed Dome Network Camera", descriptions)
            == "Q6135-LE"
        )

    def test_no_match(self, descriptions):
        assert strip_description("P3738-PLE", descriptions) == "P3738-PLE"

    def test_strips_ptz(self, descriptions):
        assert strip_description("XNV-8080R PTZ Camera", descriptions) == "XNV-8080R"

    def test_no_strip_without_word_boundary(self, descriptions):
        assert (
            strip_description("Avigilon 3.0C-H4A-25G-BO1-IR", descriptions)
            == "Avigilon 3.0C-H4A-25G-BO1-IR"
        )

    def test_strips_ir_with_whitespace(self, descriptions):
        assert strip_description("xyz IR", descriptions) == "xyz"


class TestCmdResearchDescriptionStripping:
    def test_strips_from_combined_column(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS M3216-LVE Dome Camera"),
                ("Back", "Hanwha XNO-8082R Network Camera"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        doc1 = couch_coll.find_one({"manufacturer": "axis"})
        assert doc1["model"] == "M3216-LVE"

        doc2 = couch_coll.find_one({"manufacturer": "hanwha"})
        assert doc2["model"] == "XNO-8082R"

    def test_strips_from_separate_columns(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Manufacturer", "Model"),
                ("Front", "Axis", "P3738-PLE Dome Camera"),
                ("Back", "Hanwha", "XNO-8082R Network Camera"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        doc1 = couch_coll.find_one({"manufacturer": "axis"})
        assert doc1["model"] == "P3738-PLE"

        doc2 = couch_coll.find_one({"manufacturer": "hanwha"})
        assert doc2["model"] == "XNO-8082R"

    def test_strips_mfr_prefix_from_model_column(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Manufacturer", "Model"),
                ("Front", "Advidia", "Advidia A-54-V2"),
                ("Back", "Arecont Vision", "Arecont Vision AV12176"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        doc1 = couch_coll.find_one({"manufacturer": "advidia"})
        assert doc1["model"] == "A-54-V2"

        doc2 = couch_coll.find_one({"manufacturer": "arecont"})
        assert doc2["model"] == "AV12176"

    def test_no_prompt_when_no_descriptions(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        doc = couch_coll.find_one({"manufacturer": "axis"})
        assert doc["model"] == "P3738-PLE"

    def test_deduplicates_after_stripping(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE Dome Camera"),
                ("Back", "AXIS P3738-PLE Network Camera"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        assert couch_coll.count_documents({"manufacturer": "axis"}) == 1
        doc = couch_coll.find_one({"manufacturer": "axis"})
        assert doc["model"] == "P3738-PLE"


class TestLoadGenericNamesConfig:
    def test_returns_list(self):
        generic_names = load_generic_names_config()
        assert isinstance(generic_names, list)
        assert len(generic_names) > 0

    def test_contains_expected_entries(self):
        generic_names = load_generic_names_config()
        assert "Samsung Wisenet Cameras" in generic_names
        assert "Universal Driver" in generic_names


class TestCmdResearchGenericNames:
    def test_skips_generic_names_combined_column(self, couch_coll, tmp_path, capsys):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "Samsung Wisenet Cameras"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Warning: 1 generic name(s) found" in output
        assert "Samsung Wisenet Cameras" in output
        assert couch_coll.count_documents({}) == 1
        assert couch_coll.find_one({"manufacturer": "axis"}) is not None

    def test_skips_generic_names_separate_columns(self, couch_coll, tmp_path, capsys):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Manufacturer", "Model"),
                ("Front", "Axis", "P3738-PLE"),
                ("Back", "Hanwha", "Universal Driver"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["n", "2", "3", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Warning: 1 generic name(s) found" in output
        assert "Universal Driver" in output
        assert couch_coll.count_documents({}) == 1

    def test_generic_names_not_added_to_db(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "Samsung Wisenet Cameras"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        assert couch_coll.count_documents({}) == 0

    def test_multiple_generic_names(self, couch_coll, tmp_path, capsys):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "Samsung Wisenet Cameras"),
                ("Side", "Universal Driver"),
                ("Lobby", "XProtect Express+ 2021 R1"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Warning: 3 generic name(s) found" in output
        assert couch_coll.count_documents({}) == 1

    def test_generic_name_case_insensitive(self, couch_coll, tmp_path, capsys):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "universal driver"),
                ("Back", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Warning: 1 generic name(s) found" in output
        assert couch_coll.count_documents({}) == 1


class TestCmdResearchMultiSpec:
    """Tests for --spec with multiple comma-separated fields."""

    def test_all_specs_present_not_flagged(self, couch_coll, tmp_path, capsys):
        # Camera already has both resolution and form_factor — should NOT be flagged.
        # This is the exact bug case: FD9387-HV was wrongly marked research because
        # "resolution,form_factor" was treated as a single field name.
        couch_coll.insert_one(
            {
                "manufacturer": "vivotek",
                "model": "FD9387-HV",
                "resolution": {"megapixels": 5.0},
                "form_factor": "dome",
            }
        )

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "Vivotek FD9387-HV"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="resolution,form_factor")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "already have 'resolution, form_factor'" in output
        assert couch_coll.count_documents({"status": "research"}) == 0

    def test_missing_one_spec_flagged(self, couch_coll, tmp_path, capsys):
        # Camera has resolution but not form_factor — should be flagged.
        couch_coll.insert_one(
            {
                "manufacturer": "vivotek",
                "model": "FD9387-HV",
                "resolution": {"megapixels": 5.0},
            }
        )

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "Vivotek FD9387-HV"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="resolution,form_factor")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "exist but lack 'resolution, form_factor'" in output
        doc = couch_coll.find_one({"manufacturer": "vivotek", "model": "FD9387-HV"})
        assert doc["status"] == "research"

    def test_missing_all_specs_flagged(self, couch_coll, tmp_path, capsys):
        # Camera exists but has neither spec — should be flagged.
        couch_coll.insert_one({"manufacturer": "axis", "model": "P3738-PLE"})

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="resolution,form_factor")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "exist but lack 'resolution, form_factor'" in output
        doc = couch_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert doc["status"] == "research"

    def test_null_spec_value_flagged(self, couch_coll, tmp_path, capsys):
        # Camera has form_factor explicitly set to None — should still be flagged.
        couch_coll.insert_one(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 2.0},
                "form_factor": None,
            }
        )

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="resolution,form_factor")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "exist but lack 'resolution, form_factor'" in output
        doc = couch_coll.find_one({"manufacturer": "axis", "model": "P3738-PLE"})
        assert doc["status"] == "research"

    def test_mixed_multi_spec_scenario(self, couch_coll, tmp_path, capsys):
        # One camera has all specs, one is missing a spec, one is new.
        couch_coll.insert_one(
            {
                "manufacturer": "axis",
                "model": "P3738-PLE",
                "resolution": {"megapixels": 2.0},
                "form_factor": "dome",
            }
        )
        couch_coll.insert_one(
            {
                "manufacturer": "hanwha",
                "model": "XNO-8082R",
                "resolution": {"megapixels": 2.0},
            }
        )

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "Hanwha XNO-8082R"),
                ("Side", "Bosch FLEXIDOME 5100i"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="resolution,form_factor")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "1 cameras already have 'resolution, form_factor'" in output
        assert "1 cameras exist but lack 'resolution, form_factor'" in output
        assert "1 cameras not in database" in output

        assert couch_coll.find_one({"manufacturer": "axis"}).get("status") != "research"
        assert couch_coll.find_one({"manufacturer": "hanwha"})["status"] == "research"
        assert couch_coll.find_one({"manufacturer": "bosch"})["status"] == "research"


class TestCmdResearchManufacturerFilter:
    def test_single_manufacturer_filter(self, couch_coll, tmp_path, capsys):
        couch_coll.insert_one({"manufacturer": "hanwha", "model": "XNO-8082R"})

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "Hanwha XNO-8082R"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="form_factor", manufacturer="hanwha")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Filtered out 1 camera(s)" in output
        assert couch_coll.find_one({"manufacturer": "hanwha"})["status"] == "research"
        assert couch_coll.find_one({"manufacturer": "axis"}) is None

    def test_manufacturer_filter_case_insensitive(self, couch_coll, tmp_path, capsys):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "Arecont Vision AV20175DN"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, manufacturer="Arecont")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        doc = couch_coll.find_one({"manufacturer": "arecont"})
        assert doc is not None
        assert doc["status"] == "research"

    def test_manufacturer_filter_no_cameras_match(self, couch_coll, tmp_path, capsys):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, manufacturer="arecont")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Filtered out 1 camera(s)" in output
        assert couch_coll.count_documents({}) == 0

    def test_manufacturer_filter_unknown_exits(self, couch_coll, tmp_path, capsys):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, manufacturer="aercont")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            with pytest.raises(SystemExit):
                cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Error: unknown manufacturer(s): aercont" in output
        assert "Valid manufacturers:" in output
        assert couch_coll.count_documents({}) == 0

    def test_manufacturer_filter_partial_unknown_exits(
        self, couch_coll, tmp_path, capsys
    ):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, manufacturer="axis,foobarcorp")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            with pytest.raises(SystemExit):
                cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Error: unknown manufacturer(s): foobarcorp" in output
        assert couch_coll.count_documents({}) == 0

    def test_multiple_manufacturers_comma_separated(self, couch_coll, tmp_path, capsys):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "Hanwha XNO-8082R"),
                ("Side", "Bosch FLEXIDOME 5100i"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, manufacturer="axis,bosch")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Filtered out 1 camera(s)" in output
        assert couch_coll.find_one({"manufacturer": "axis"}) is not None
        assert couch_coll.find_one({"manufacturer": "bosch"}) is not None
        assert couch_coll.find_one({"manufacturer": "hanwha"}) is None

    def test_manufacturer_filter_with_existing_cameras(
        self, couch_coll, tmp_path, capsys
    ):
        couch_coll.insert_one(
            {"manufacturer": "arecont", "model": "AV20175DN", "form_factor": "dome"}
        )
        couch_coll.insert_one({"manufacturer": "arecont", "model": "AV30165"})

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "Arecont Vision AV20175DN"),
                ("Back", "Arecont Vision AV30165"),
                ("Side", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="form_factor", manufacturer="arecont")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "1 cameras already have 'form_factor'" in output
        assert "1 cameras not in database" not in output.replace("Filtered", "")
        doc = couch_coll.find_one({"manufacturer": "arecont", "model": "AV30165"})
        assert doc["status"] == "research"
        assert couch_coll.find_one({"manufacturer": "axis"}) is None

    def test_no_manufacturer_filter_processes_all(self, couch_coll, tmp_path):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "Hanwha XNO-8082R"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path)

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        assert couch_coll.count_documents({}) == 2

    def test_manufacturer_filter_skipped_message(self, couch_coll, tmp_path, capsys):
        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "AXIS P3738-PLE"),
                ("Back", "Hanwha XNO-8082R"),
                ("Side", "Bosch FLEXIDOME 5100i"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, manufacturer="axis")

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "Filtered out 2 camera(s)" in output
        assert "hanwha XNO-8082R" in output
        assert "bosch FLEXIDOME 5100i" in output

    def test_manufacturer_filter_with_dry_run(self, couch_coll, tmp_path, capsys):
        couch_coll.insert_one({"manufacturer": "arecont", "model": "AV20175DN"})

        sheet_path = _make_spreadsheet(
            [
                ("Location", "Camera Make/Model"),
                ("Front", "Arecont Vision AV20175DN"),
                ("Back", "AXIS P3738-PLE"),
            ],
            tmp_path / "test.xlsx",
        )
        args = _make_args(sheet_path, spec="form_factor", manufacturer="arecont")
        args.dry_run = True

        with patch("builtins.input", side_effect=["y", "2", "", "", "n"]):
            cmd_research(args, coll=couch_coll)

        output = capsys.readouterr().out
        assert "[DRY RUN]" in output
        assert couch_coll.find_one({"manufacturer": "arecont"}).get("status") is None


class TestClearResearch:
    def test_clears_research_status(self, couch_coll, capsys):
        couch_coll.insert_one(
            {"manufacturer": "axis", "model": "P3738-PLE", "status": "research", "to_research": ["resolution"]}
        )
        couch_coll.insert_one(
            {"manufacturer": "hanwha", "model": "XNO-8082R", "status": "research", "to_research": ["resolution"]}
        )
        couch_coll.insert_one(
            {"manufacturer": "bosch", "model": "FLEXIDOME 5100i", "status": "review"}
        )

        cmd_research(_make_args(None, clear=True), coll=couch_coll)

        output = capsys.readouterr().out
        assert "Cleared research status from 2 camera(s)" in output

        doc = couch_coll.find_one({"manufacturer": "axis"})
        assert doc.get("status") is None
        assert doc.get("to_research") is None

        doc = couch_coll.find_one({"manufacturer": "hanwha"})
        assert doc.get("status") is None

        # non-research cameras untouched
        doc = couch_coll.find_one({"manufacturer": "bosch"})
        assert doc["status"] == "review"

    def test_clear_with_no_tagged_cameras(self, couch_coll, capsys):
        couch_coll.insert_one({"manufacturer": "axis", "model": "P3738-PLE"})

        cmd_research(_make_args(None, clear=True), coll=couch_coll)

        assert "No cameras tagged for research." in capsys.readouterr().out

    def test_clear_dry_run(self, couch_coll, capsys):
        couch_coll.insert_one(
            {"manufacturer": "axis", "model": "P3738-PLE", "status": "research", "to_research": ["resolution"]}
        )

        cmd_research(_make_args(None, clear=True, dry_run=True), coll=couch_coll)

        output = capsys.readouterr().out
        assert "[DRY RUN]" in output
        assert couch_coll.find_one({"manufacturer": "axis"})["status"] == "research"
