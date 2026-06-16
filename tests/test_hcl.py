from unittest.mock import MagicMock, patch

import pytest

from modules.hcl import (
    _bare_model,
    _compute_new_hcl,
    _find_similar_hcl_models,
    _norm_model,
    build_hcl_lookup,
    build_hcl_models_by_mfr,
    parse_hcl_csv,
)

SAMPLE_CSV = """Verkada Command Connector Hardware Compatibility List
Below is a list all non-Verkada cameras that are currently compatible with Command Connector.
https://www.verkada.com/security-cameras/command-connector/hcl/#camerarequest

Manufacturer,Model Name,Minimum Firmware Supported,Notes
Axis Communications,P3707-PE,5.51.3.1,
Arecont Vision,AV20175DN,65200,
Advidia,A-300,V5.4.20 build 170414,
i-PRO/Panasonic,WV-S2231L,4.8,
"""


@pytest.fixture
def mfr_config():
    from modules.camera_processing import load_manufacturer_config

    return load_manufacturer_config()


@pytest.fixture
def parsed_rows():
    return parse_hcl_csv(SAMPLE_CSV)


def test_parse_hcl_skips_banner_lines(parsed_rows):
    assert len(parsed_rows) == 4
    assert parsed_rows[0]["manufacturer"] == "Axis Communications"
    assert parsed_rows[0]["model"] == "P3707-PE"
    assert parsed_rows[0]["minimum_firmware_version"] == "5.51.3.1"
    assert parsed_rows[0]["notes"] is None


def test_parse_hcl_strips_whitespace_and_empty():
    rows = parse_hcl_csv(
        "preamble\n"
        "Manufacturer,Model Name,Minimum Firmware Supported,Notes\n"
        "Axis Communications,  P3707-PE ,5.51.3.1,  streaming note  \n"
        "Hikvision,,1.0,\n"
    )
    assert len(rows) == 1
    assert rows[0]["model"] == "P3707-PE"
    assert rows[0]["notes"] == "streaming note"


def test_build_hcl_lookup_maps_manufacturers(parsed_rows, mfr_config):
    lookup, skipped = build_hcl_lookup(parsed_rows, mfr_config)
    assert ("axis", "p3707-pe") in lookup
    assert ("arecont", "av20175dn") in lookup
    assert ("advidia", "a-300") in lookup
    assert ("panasonic", "wv-s2231l") in lookup
    assert skipped == set()


def test_build_hcl_lookup_skips_unknown_manufacturers(mfr_config):
    rows = [
        {"manufacturer": "Mars Robots", "model": "X-1", "minimum_firmware_version": "1", "notes": None},
        {"manufacturer": "Axis Communications", "model": "P3707-PE", "minimum_firmware_version": "1", "notes": None},
    ]
    lookup, skipped = build_hcl_lookup(rows, mfr_config)
    assert ("axis", "p3707-pe") in lookup
    assert skipped == {"Mars Robots"}


def test_build_hcl_lookup_keeps_first_on_duplicate(mfr_config):
    rows = [
        {"manufacturer": "Axis", "model": "P3707-PE", "minimum_firmware_version": "1.0", "notes": None},
        {"manufacturer": "Axis", "model": "P3707-PE", "minimum_firmware_version": "2.0", "notes": "newer"},
    ]
    lookup, _ = build_hcl_lookup(rows, mfr_config)
    assert lookup[("axis", "p3707-pe")]["minimum_firmware_version"] == "1.0"


def test_bare_model_strips_manufacturer_prefix(mfr_config):
    assert _bare_model("Advidia A-300", "advidia", mfr_config) == "A-300"
    assert _bare_model("Axis P3707-PE", "axis", mfr_config) == "P3707-PE"
    assert _bare_model("Sony SNC-DH160", "sony", mfr_config) == "SNC-DH160"


def test_bare_model_passes_through_when_no_prefix(mfr_config):
    assert _bare_model("AV20175DN", "arecont", mfr_config) == "AV20175DN"
    assert _bare_model("P3707-PE", "axis", mfr_config) == "P3707-PE"


def test_compute_new_hcl_match(parsed_rows, mfr_config):
    lookup, _ = build_hcl_lookup(parsed_rows, mfr_config)
    doc = {"manufacturer": "axis", "model": "Axis P3707-PE"}
    new = _compute_new_hcl(doc, lookup, mfr_config)
    assert new == {"listed": True, "minimum_firmware_version": "5.51.3.1"}


def test_compute_new_hcl_includes_notes(parsed_rows, mfr_config):
    rows = parse_hcl_csv(
        "Manufacturer,Model Name,Minimum Firmware Supported,Notes\n"
        "Hanwha Techwin,PNM-8082VT,2.01,Streaming limitation note\n"
    )
    lookup, _ = build_hcl_lookup(rows, mfr_config)
    doc = {"manufacturer": "hanwha", "model": "PNM-8082VT"}
    new = _compute_new_hcl(doc, lookup, mfr_config)
    assert new["notes"] == "Streaming limitation note"


def test_compute_new_hcl_no_match_returns_false(parsed_rows, mfr_config):
    lookup, _ = build_hcl_lookup(parsed_rows, mfr_config)
    doc = {"manufacturer": "axis", "model": "FAKE-MODEL-999"}
    assert _compute_new_hcl(doc, lookup, mfr_config) == {"listed": False}


def test_compute_new_hcl_skips_missing_manufacturer_or_model(parsed_rows, mfr_config):
    lookup, _ = build_hcl_lookup(parsed_rows, mfr_config)
    assert _compute_new_hcl({"model": "P3707-PE"}, lookup, mfr_config) is None
    assert _compute_new_hcl({"manufacturer": "axis"}, lookup, mfr_config) is None
    assert _compute_new_hcl({}, lookup, mfr_config) is None


def test_compute_new_hcl_matches_via_also_matches(parsed_rows, mfr_config):
    """M3027-PVE doc has also_matches=['M3027']; HCL lists 'M3027'."""
    rows = parse_hcl_csv(
        "Manufacturer,Model Name,Minimum Firmware Supported,Notes\n"
        "Axis Communications,M3027,5.55.1,\n"
    )
    lookup, _ = build_hcl_lookup(rows, mfr_config)
    doc = {"manufacturer": "axis", "model": "M3027-PVE", "also_matches": ["M3027"]}
    new = _compute_new_hcl(doc, lookup, mfr_config)
    assert new == {"listed": True, "minimum_firmware_version": "5.55.1"}


def test_compute_new_hcl_matches_via_slash_separated_alias(parsed_rows, mfr_config):
    """also_matches value 'P3346/P3346V/P3346VE' should try each piece."""
    rows = parse_hcl_csv(
        "Manufacturer,Model Name,Minimum Firmware Supported,Notes\n"
        "Axis Communications,P3346VE,9.0,\n"
    )
    lookup, _ = build_hcl_lookup(rows, mfr_config)
    doc = {
        "manufacturer": "axis",
        "model": "P3346-Old",
        "also_matches": ["P3346/P3346V/P3346VE"],
    }
    new = _compute_new_hcl(doc, lookup, mfr_config)
    assert new == {"listed": True, "minimum_firmware_version": "9.0"}


def test_compute_new_hcl_prefers_primary_model_over_alias(parsed_rows, mfr_config):
    """If both primary and alias match, the primary model's entry wins."""
    rows = parse_hcl_csv(
        "Manufacturer,Model Name,Minimum Firmware Supported,Notes\n"
        "Axis Communications,M3027-PVE,9.9,\n"
        "Axis Communications,M3027,1.0,\n"
    )
    lookup, _ = build_hcl_lookup(rows, mfr_config)
    doc = {"manufacturer": "axis", "model": "M3027-PVE", "also_matches": ["M3027"]}
    new = _compute_new_hcl(doc, lookup, mfr_config)
    assert new["minimum_firmware_version"] == "9.9"


def test_compute_new_hcl_no_match_even_with_also_matches(parsed_rows, mfr_config):
    lookup, _ = build_hcl_lookup(parsed_rows, mfr_config)
    doc = {
        "manufacturer": "axis",
        "model": "FAKE-999",
        "also_matches": ["ALSO-FAKE", "STILL-FAKE/FAKEST"],
    }
    assert _compute_new_hcl(doc, lookup, mfr_config) == {"listed": False}


def test_find_similar_hcl_models_finds_av_prefix(parsed_rows, mfr_config):
    models_by_mfr = build_hcl_models_by_mfr(parsed_rows, mfr_config)
    # DB stores "20175DN" (no AV prefix), HCL has "AV20175DN"
    hits = _find_similar_hcl_models("20175DN", "arecont", models_by_mfr)
    assert hits == ["AV20175DN"]


def test_find_similar_hcl_models_no_candidates(parsed_rows, mfr_config):
    models_by_mfr = build_hcl_models_by_mfr(parsed_rows, mfr_config)
    assert _find_similar_hcl_models("XYZ", "arecont", models_by_mfr) == []
    assert _find_similar_hcl_models("XYZ", "nonexistent_mfr", models_by_mfr) == []


def test_norm_model_handles_none_and_whitespace():
    assert _norm_model("  P3707-PE  ") == "p3707-pe"
    assert _norm_model(None) == ""
    assert _norm_model("") == ""


def _parse_args(**kwargs):
    args = MagicMock()
    args.manufacturer = kwargs.get("manufacturer")
    args.dry_run = kwargs.get("dry_run", False)
    return args


def test_cmd_hcl_sync_dry_run_writes_nothing(parsed_rows, mfr_config):
    coll = MagicMock()
    coll.find.return_value = []

    csv_text = "Manufacturer,Model Name,Minimum Firmware Supported,Notes\nAxis,P3707-PE,1.0,\n"
    with patch("modules.hcl.download_hcl_csv", return_value=csv_text):
        from modules.hcl import cmd_hcl_sync

        cmd_hcl_sync(_parse_args(dry_run=True), coll=coll)

    coll.update_one.assert_not_called()


def test_cmd_hcl_sync_applies_on_hcl_match():
    coll = MagicMock()
    doc = {"_id": "abc", "manufacturer": "axis", "model": "P3707-PE", "verkada_hcl": {"listed": False}}
    coll.find.return_value = [doc]

    csv_text = "Manufacturer,Model Name,Minimum Firmware Supported,Notes\nAxis,P3707-PE,5.51.3.1,\n"
    with patch("modules.hcl.download_hcl_csv", return_value=csv_text):
        from modules.hcl import cmd_hcl_sync

        cmd_hcl_sync(_parse_args(dry_run=False), coll=coll)

    coll.update_one.assert_called_once()
    args, _ = coll.update_one.call_args
    assert args[0] == {"_id": "abc"}
    assert args[1] == {"$set": {"verkada_hcl": {"listed": True, "minimum_firmware_version": "5.51.3.1"}}}
