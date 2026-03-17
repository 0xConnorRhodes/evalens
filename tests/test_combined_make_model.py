#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "hypothesis",
#   "pyyaml",
#   "iterfzf",
#   "xlsxwriter",
#   "openpyxl",
# ]
# ///
"""
Tests for combined make/model column detection and splitting.
"""

import sys
import unittest
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).parent.parent / "module"))

from camdb.cli import detect_combined_make_model, split_make_model


KNOWN = {"axis", "hanwha", "arecont", "sony", "panasonic", "bosch"}


class TestDetectCombinedMakeModel(unittest.TestCase):
    def test_majority_match_returns_true(self):
        values = ["Axis P3738-PLE", "Axis M3106", "Axis P1448", "Sony SNC-VM772R", "random stuff"]
        self.assertTrue(detect_combined_make_model(values, KNOWN))

    def test_no_match_returns_false(self):
        values = ["P3738-PLE", "M3106", "P1448"]
        self.assertFalse(detect_combined_make_model(values, KNOWN))

    def test_empty_list_returns_false(self):
        self.assertFalse(detect_combined_make_model([], KNOWN))

    def test_all_empty_strings_returns_false(self):
        self.assertFalse(detect_combined_make_model(["", "  ", ""], KNOWN))

    def test_match_with_some_empties(self):
        values = ["Axis P3738-PLE", "", "Hanwha XNV-8080R", "", "Bosch NDC-255-P"]
        self.assertTrue(detect_combined_make_model(values, KNOWN))

    def test_threshold_boundary_exactly_at_50_percent_true(self):
        # 2 of 4 non-empty = exactly 50% → True
        values = ["Axis P3738", "Hanwha XNV", "unknown model A", "unknown model B"]
        self.assertTrue(detect_combined_make_model(values, KNOWN, threshold=0.5))

    def test_threshold_boundary_just_below_50_percent_false(self):
        # 1 of 3 non-empty ≈ 33% → False at 0.5
        values = ["Axis P3738", "unknown model A", "unknown model B"]
        self.assertFalse(detect_combined_make_model(values, KNOWN, threshold=0.5))

    def test_case_insensitive_matching(self):
        values = ["AXIS P3738-PLE", "HANWHA XNV-8080R", "SONY SNC-VM772R"]
        self.assertTrue(detect_combined_make_model(values, KNOWN))

    def test_single_matching_value_returns_true(self):
        self.assertTrue(detect_combined_make_model(["Axis P3738"], KNOWN))

    def test_single_non_matching_value_returns_false(self):
        self.assertFalse(detect_combined_make_model(["UnknownBrand X200"], KNOWN))


class TestSplitMakeModel(unittest.TestCase):
    def test_basic_split(self):
        self.assertEqual(split_make_model("Axis P1448"), ("Axis", "P1448"))

    def test_multi_word_model(self):
        self.assertEqual(split_make_model("Axis M3106-L Mk II"), ("Axis", "M3106-L Mk II"))

    def test_no_space(self):
        self.assertEqual(split_make_model("Axis"), ("Axis", ""))

    def test_empty_string(self):
        self.assertEqual(split_make_model(""), ("", ""))



class TestSplitMakeModelProperty(unittest.TestCase):
    @given(
        mfr=st.text(alphabet=st.characters(blacklist_characters=" \t\n\r"), min_size=1),
        model=st.text(min_size=1),
    )
    @settings(max_examples=200)
    def test_roundtrip_single_word_manufacturer(self, mfr, model):
        result_mfr, result_model = split_make_model(mfr + " " + model)
        self.assertEqual(result_mfr, mfr.strip())
        self.assertEqual(result_model, model.strip())


if __name__ == "__main__":
    unittest.main()
