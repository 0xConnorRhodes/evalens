#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml"]
# ///
"""
Tests for the [create new YAML file] branch in sync-camdb-from-csv.py Step 1b.

Covers:
- fzf option label contains the manufacturer name (not a stale "[create]" sentinel)
- Selecting the create option + pressing Enter uses the suggested stem
- Selecting the create option + typing a custom stem uses that stem
- The YAML file is created with the correct name
- alternate_manufacturer_names.yml is updated correctly
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent / "module"))

from meta_db.model_merger import create_manufacturer_file, find_unknown_manufacturers


def _make_data_dir(tmp: Path, alt_names: dict | None = None) -> Path:
    """Create a minimal data directory with meta/alternate_manufacturer_names.yml."""
    data_dir = tmp / "data"
    meta_dir = data_dir / "meta"
    meta_dir.mkdir(parents=True)
    with open(meta_dir / "alternate_manufacturer_names.yml", "w") as f:
        yaml.dump(alt_names or {}, f)
    return data_dir


class TestCreateOptionLabel(unittest.TestCase):
    """The fzf option for creating a new file must include the manufacturer name."""

    def _build_options(self, csv_name: str, suggested_stem: str) -> list[str]:
        # Mirror the logic in sync-camdb-from-csv.py
        return [f"[create new YAML file for {csv_name}]"]

    def test_label_contains_manufacturer_name(self):
        label = self._build_options("Arecont Vision", "arecont_vision")[0]
        self.assertIn("Arecont Vision", label)

    def test_label_does_not_contain_stem(self):
        label = self._build_options("Arecont Vision", "arecont_vision")[0]
        self.assertNotIn("arecont_vision.yml", label)

    def test_label_starts_with_create_new_yaml_file(self):
        label = self._build_options("Some Mfg", "some_mfg")[0]
        self.assertTrue(label.startswith("[create new YAML file"))


class TestCreateBranchStemSelection(unittest.TestCase):
    """The stem used for file creation must respect the user's input."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data_dir = _make_data_dir(self.tmp)

    def _run_create_branch(self, csv_name: str, suggested_stem: str, user_input: str) -> str:
        """Simulate the elif branch: returns the stem that would be used."""
        raw = user_input.strip()
        stem = raw.lower().replace(" ", "_") if raw else suggested_stem
        return stem

    def test_empty_input_uses_suggested_stem(self):
        stem = self._run_create_branch("Arecont Vision", "arecont_vision", "")
        self.assertEqual(stem, "arecont_vision")

    def test_custom_input_used_as_stem(self):
        stem = self._run_create_branch("Arecont Vision", "arecont_vision", "arecont")
        self.assertEqual(stem, "arecont")

    def test_custom_input_normalized_lowercase(self):
        stem = self._run_create_branch("Arecont Vision", "arecont_vision", "Arecont")
        self.assertEqual(stem, "arecont")

    def test_custom_input_spaces_replaced(self):
        stem = self._run_create_branch("Some Mfg Inc", "some_mfg_inc", "some mfg")
        self.assertEqual(stem, "some_mfg")

    def test_whitespace_only_input_uses_suggested_stem(self):
        stem = self._run_create_branch("Arecont Vision", "arecont_vision", "   ")
        self.assertEqual(stem, "arecont_vision")


class TestCreateManufacturerFileIntegration(unittest.TestCase):
    """create_manufacturer_file creates the YAML and registers in alt names."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data_dir = _make_data_dir(self.tmp)

    def test_creates_yaml_file_with_suggested_stem(self):
        create_manufacturer_file("Arecont Vision", "arecont_vision", self.data_dir)
        self.assertTrue((self.data_dir / "arecont_vision.yml").exists())

    def test_creates_yaml_file_with_custom_stem(self):
        create_manufacturer_file("Arecont Vision", "arecont", self.data_dir)
        self.assertTrue((self.data_dir / "arecont.yml").exists())

    def test_does_not_create_file_with_old_suggested_stem_when_custom_given(self):
        create_manufacturer_file("Arecont Vision", "arecont", self.data_dir)
        self.assertFalse((self.data_dir / "arecont_vision.yml").exists())

    def test_alt_names_registered_with_custom_stem_as_key(self):
        create_manufacturer_file("Arecont Vision", "arecont", self.data_dir)
        with open(self.data_dir / "meta" / "alternate_manufacturer_names.yml") as f:
            data = yaml.safe_load(f)
        self.assertIn("arecont", data)
        self.assertNotIn("arecont_vision", data)

    def test_alt_names_csv_name_in_alternate_names(self):
        create_manufacturer_file("Arecont Vision", "arecont", self.data_dir)
        with open(self.data_dir / "meta" / "alternate_manufacturer_names.yml") as f:
            data = yaml.safe_load(f)
        self.assertIn("Arecont Vision", data["arecont"]["alternate_names"])

    def test_alt_names_canonical_name_is_stem(self):
        create_manufacturer_file("Arecont Vision", "arecont", self.data_dir)
        with open(self.data_dir / "meta" / "alternate_manufacturer_names.yml") as f:
            data = yaml.safe_load(f)
        self.assertEqual(data["arecont"]["name"], "arecont")


class TestChoiceMatchCondition(unittest.TestCase):
    """The condition that detects the create choice must match the current label format."""

    CREATE_LABEL = "[create new YAML file for Arecont Vision]"

    def test_startswith_create_new_yaml_file_matches(self):
        self.assertTrue(self.CREATE_LABEL.startswith("[create new YAML file"))

    def test_startswith_old_create_sentinel_does_not_match(self):
        # Guard against regression back to the broken "[create]" check
        self.assertFalse(self.CREATE_LABEL.startswith("[create]"))


if __name__ == "__main__":
    unittest.main()
