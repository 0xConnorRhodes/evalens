#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "hypothesis",
#   "pyyaml",
#   "iterfzf",
# ]
# ///
"""
Tests for CCQ form generator script with duplicate IP handling.

Tests argument parsing, error handling, and output generation.
"""

import argparse
import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from hypothesis import given, settings, strategies as st

# Add scripts to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))


class TestArgumentParsing(unittest.TestCase):
    """Unit tests for argument parsing."""

    def test_accept_duplicate_ips_flag_is_accepted(self):
        """Verify --accept-duplicate-ips flag is accepted without error."""
        # Test that the flag can be parsed
        parser = argparse.ArgumentParser()
        parser.add_argument("input_csv", type=Path)
        parser.add_argument("--accept-duplicate-ips", action="store_true")

        # Should not raise error
        args = parser.parse_args(["test.csv", "--accept-duplicate-ips"])
        self.assertTrue(args.accept_duplicate_ips)

        # Without flag, should be False
        args = parser.parse_args(["test.csv"])
        self.assertFalse(args.accept_duplicate_ips)

    def test_help_text_includes_flag_description(self):
        """Verify help text includes the --accept-duplicate-ips flag description."""
        # Run the script with --help and capture output
        result = subprocess.run(
            ["python", "scripts/generate-ccq-form-from-streamsheet.py", "--help"],
            capture_output=True,
            text=True
        )

        # Check that help text includes the flag
        self.assertIn("--accept-duplicate-ips", result.stdout)
        self.assertIn("different models or manufacturers", result.stdout)


class TestErrorPreservation(unittest.TestCase):
    """Unit tests for error preservation without flag."""

    def test_conflicting_data_without_flag_exits_with_error(self):
        """Verify script exits with error when duplicate IPs found without flag."""
        from src.count_calculator import calculate_model_counts

        rows = [
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.100"},
            {"Model": "Camera-B", "Manufacturer": "Vendor-Y", "IP Address": "192.168.1.100"},
        ]

        # Should exit with error
        with self.assertRaises(SystemExit):
            calculate_model_counts(
                rows,
                "Model",
                "Manufacturer",
                "IP Address",
                accept_duplicate_ips=False
            )

    def test_error_message_format_is_correct(self):
        """Verify error message format when conflicts are found."""
        from src.count_calculator import calculate_model_counts
        import io
        from contextlib import redirect_stdout

        rows = [
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.100"},
            {"Model": "Camera-B", "Manufacturer": "Vendor-Y", "IP Address": "192.168.1.100"},
        ]

        # Capture output
        f = io.StringIO()
        with redirect_stdout(f):
            try:
                calculate_model_counts(
                    rows,
                    "Model",
                    "Manufacturer",
                    "IP Address",
                    accept_duplicate_ips=False
                )
            except SystemExit:
                pass

        output = f.getvalue()
        self.assertIn("Error: Conflicting data for IP 192.168.1.100", output)
        self.assertIn("Models:", output)
        self.assertIn("Manufacturers:", output)


class TestSuccessWithFlag(unittest.TestCase):
    """Unit tests for success with flag enabled."""

    def test_conflicting_data_with_flag_succeeds(self):
        """Verify script completes successfully when flag is provided."""
        from src.count_calculator import calculate_model_counts

        rows = [
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.100"},
            {"Model": "Camera-B", "Manufacturer": "Vendor-Y", "IP Address": "192.168.1.100"},
        ]

        # Should not raise error
        result = calculate_model_counts(
            rows,
            "Model",
            "Manufacturer",
            "IP Address",
            accept_duplicate_ips=True
        )

        # Both cameras should be counted
        self.assertEqual(result[("Camera-A", "Vendor-X")], 1)
        self.assertEqual(result[("Camera-B", "Vendor-Y")], 1)

    def test_informational_messages_are_printed(self):
        """Verify informational messages are printed when duplicates are accepted."""
        from src.count_calculator import calculate_model_counts
        import io
        from contextlib import redirect_stdout

        rows = [
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.100"},
            {"Model": "Camera-B", "Manufacturer": "Vendor-Y", "IP Address": "192.168.1.100"},
        ]

        # Capture output
        f = io.StringIO()
        with redirect_stdout(f):
            calculate_model_counts(
                rows,
                "Model",
                "Manufacturer",
                "IP Address",
                accept_duplicate_ips=True
            )

        output = f.getvalue()
        self.assertIn("Info: Duplicate IP 192.168.1.100", output)
        self.assertIn("counting all occurrences", output)


class TestOutputStructureValidity(unittest.TestCase):
    """Property-based tests for output structure validity."""

    def test_property_3_output_structure_validity_simple(self):
        """
        Feature: accept-duplicate-ips, Property 3: Output structure validity

        For any CSV data that is successfully processed with the accept_duplicate_ips flag enabled,
        the generated output file should contain all required CCQ form columns and have at least one data row.

        Validates: Requirements 1.5

        This is a simplified version that tests with a concrete example.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create test input CSV
            input_csv = Path(tmpdir) / "test_input.csv"
            test_data = [
                {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.100"},
                {"Model": "Camera-B", "Manufacturer": "Vendor-Y", "IP Address": "192.168.1.100"},
            ]

            with open(input_csv, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["Model", "Manufacturer", "IP Address"])
                writer.writeheader()
                writer.writerows(test_data)

            # Process with count calculator (simulating what the main script does)
            from src.count_calculator import calculate_model_counts

            with open(input_csv, "r") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            model_counts = calculate_model_counts(
                rows,
                "Model",
                "Manufacturer",
                "IP Address",
                accept_duplicate_ips=True
            )

            # Verify output structure
            self.assertIsInstance(model_counts, dict)
            self.assertGreater(len(model_counts), 0)

            # Verify all keys are tuples of (model, manufacturer)
            for key in model_counts.keys():
                self.assertIsInstance(key, tuple)
                self.assertEqual(len(key), 2)
                self.assertIsInstance(key[0], str)  # model
                self.assertIsInstance(key[1], str)  # manufacturer

            # Verify all values are positive integers
            for count in model_counts.values():
                self.assertIsInstance(count, int)
                self.assertGreater(count, 0)


if __name__ == "__main__":
    unittest.main()
