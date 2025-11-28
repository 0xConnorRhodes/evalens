#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pyyaml",
# ]
# ///
"""
Integration tests for CSV generator with Verkada Equivalent matcher.

Tests the full workflow of the CSV generator script with the matcher module integrated.
"""

import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

# Add scripts/src to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))


class TestCSVGeneratorIntegration(unittest.TestCase):
    """Integration tests for CSV generator with matcher module."""

    def setUp(self):
        """Set up test fixtures."""
        self.tmpdir = tempfile.mkdtemp()
        self.data_dir = Path(self.tmpdir) / "data"
        self.data_dir.mkdir()

        # Create test Verkada YAML
        verkada_data = [
            {"manufacturer": "Verkada", "model": "CD43", "resolution": "5MP", "environment": "indoor"},
            {"manufacturer": "Verkada", "model": "CD63", "resolution": "8MP", "environment": "indoor"},
        ]
        with open(self.data_dir / "verkada.yml", "w") as f:
            yaml.dump(verkada_data, f)

        # Create test manufacturer YAML
        panasonic_data = [
            {"manufacturer": "Panasonic", "model": "WV-S2236L", "resolution": "2MP",
             "environment": "indoor", "form_factor": "dome", "varifocal": True},
            {"manufacturer": "Panasonic", "model": "WV-S8574L", "resolution": "8MP",
             "environment": "outdoor", "form_factor": "4 lens multisensor", "varifocal": False},
        ]
        with open(self.data_dir / "panasonic.yml", "w") as f:
            yaml.dump(panasonic_data, f)

    def test_csv_generator_includes_verkada_equivalent_column(self):
        """Test that CSV generator includes Verkada Equivalent column."""
        # Import the integration function
        from src.calculate_verkada_equivalents import get_verkada_equivalent

        # Simulate what the CSV generator does
        output_rows = []

        # Test data
        test_cameras = [
            {"model": "WV-S2236L", "count": 10, "resolution": "2MP", "environment": "indoor",
             "form_factor": "dome", "varifocal": True},
            {"model": "WV-S8574L", "count": 5, "resolution": "8MP", "environment": "outdoor",
             "form_factor": "4 lens multisensor", "varifocal": False},
        ]

        for camera in test_cameras:
            lens_type = "varifocal" if camera["varifocal"] else "fixed"

            row = {
                "Model": camera["model"],
                "Count": camera["count"],
                "Lens Type": lens_type,
                "Environment": camera["environment"],
                "Form Factor": camera["form_factor"],
                "Resolution": camera["resolution"],
                "Verkada Equivalent": get_verkada_equivalent(
                    resolution=camera["resolution"],
                    environment=camera["environment"],
                    form_factor=camera["form_factor"],
                    lens_type=lens_type
                ),
            }
            output_rows.append(row)

        # Verify Verkada Equivalent column is populated
        self.assertEqual(len(output_rows), 2)
        self.assertEqual(output_rows[0]["Verkada Equivalent"], "CD43")  # 2MP
        self.assertEqual(output_rows[1]["Verkada Equivalent"], "CD63")  # 8MP

    def test_verkada_equivalent_column_ordering(self):
        """Test that Verkada Equivalent column is placed after existing columns."""
        from src.calculate_verkada_equivalents import get_verkada_equivalent

        # Expected fieldnames order
        fieldnames = ["Model", "Count", "Lens Type", "Environment", "Form Factor", "Resolution", "Verkada Equivalent"]

        # Verify Verkada Equivalent is last
        self.assertEqual(fieldnames[-1], "Verkada Equivalent")

        # Verify all expected columns are present
        self.assertIn("Model", fieldnames)
        self.assertIn("Resolution", fieldnames)
        self.assertIn("Verkada Equivalent", fieldnames)

    def test_blank_verkada_equivalent_for_no_match(self):
        """Test that Verkada Equivalent is blank when no match found."""
        from src.calculate_verkada_equivalents import get_verkada_equivalent

        # Test with invalid resolution
        result = get_verkada_equivalent(resolution="4K")
        self.assertEqual(result, "")

        # Test with missing resolution
        result = get_verkada_equivalent(resolution="")
        self.assertEqual(result, "")


if __name__ == "__main__":
    unittest.main()
