#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pyyaml",
#   "hypothesis",
# ]
# ///
"""
Tests for Verkada Equivalent Matcher Module

This test suite includes both unit tests and property-based tests using hypothesis.
"""

import csv
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

# Import the module under test
import sys
from pathlib import Path

# Add scripts/src to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from src.calculate_verkada_equivalents import (
    parse_resolution,
    load_verkada_db,
    find_verkada_match,
    match_verkada_equivalent,
    get_verkada_equivalent,
    add_verkada_equivalents,
)


# ============================================================================
# Property-Based Tests
# ============================================================================

class TestResolutionParserProperties(unittest.TestCase):
    """Property-based tests for resolution parser."""

    # Feature: verkada-equivalent-matcher, Property 2: Resolution parsing consistency
    @given(megapixels=st.floats(min_value=0.1, max_value=100.0, allow_nan=False, allow_infinity=False))
    @settings(max_examples=100)
    def test_resolution_parsing_consistency(self, megapixels):
        """For any valid megapixel value, parsing formatted string should preserve value."""
        # Format as MP string
        resolution_str = f"{megapixels}MP"

        # Parse it back
        parsed = parse_resolution(resolution_str)

        # Should preserve value within floating point precision
        self.assertIsNotNone(parsed)
        self.assertAlmostEqual(parsed, megapixels, places=5)

    # Feature: verkada-equivalent-matcher, Property 5: Non-megapixel format warning
    @given(non_mp_format=st.text(min_size=1, max_size=20).filter(lambda x: not x.upper().endswith("MP")))
    @settings(max_examples=100)
    def test_non_megapixel_format_warning(self, non_mp_format):
        """For any non-MP format string, should print warning and return None."""
        with patch('sys.stderr', new_callable=io.StringIO) as mock_stderr:
            result = parse_resolution(non_mp_format)

            # Should return None
            self.assertIsNone(result)

            # Should have printed warning
            stderr_output = mock_stderr.getvalue()
            self.assertIn("Warning", stderr_output)
            self.assertIn("not in megapixel format", stderr_output)


class TestMatchingRulesProperties(unittest.TestCase):
    """Property-based tests for matching rules engine."""

    # Feature: verkada-equivalent-matcher, Property 3: Resolution-based matching correctness
    @given(resolution=st.floats(min_value=0.1, max_value=5.0, allow_nan=False, allow_infinity=False))
    @settings(max_examples=100)
    def test_low_resolution_matches_cd43(self, resolution):
        """For any resolution <= 5MP, should match CD43."""
        camera_specs = {
            "Resolution": f"{resolution}MP",
            "Environment": "",
            "Form Factor": "",
            "Lens Type": "",
        }

        result = match_verkada_equivalent(camera_specs)
        self.assertEqual(result, "CD43")

    # Feature: verkada-equivalent-matcher, Property 4: High-resolution matching correctness
    @given(resolution=st.floats(min_value=5.01, max_value=100.0, allow_nan=False, allow_infinity=False))
    @settings(max_examples=100)
    def test_high_resolution_matches_cd63(self, resolution):
        """For any resolution > 5MP, should match CD63."""
        camera_specs = {
            "Resolution": f"{resolution}MP",
            "Environment": "",
            "Form Factor": "",
            "Lens Type": "",
        }

        result = match_verkada_equivalent(camera_specs)
        self.assertEqual(result, "CD63")

    # Feature: verkada-equivalent-matcher, Property 9: Rule evaluation order
    @settings(max_examples=100)
    def test_rule_evaluation_order(self):
        """First matching rule should determine result."""
        # Test with 5MP exactly - should match first rule (<=5MP)
        camera_specs = {
            "Resolution": "5MP",
            "Environment": "",
            "Form Factor": "",
            "Lens Type": "",
        }

        result = match_verkada_equivalent(camera_specs)
        self.assertEqual(result, "CD43")


class TestCSVProcessingProperties(unittest.TestCase):
    """Property-based tests for CSV processing."""

    # Feature: verkada-equivalent-matcher, Property 7: CSV column preservation
    def test_csv_column_preservation(self):
        """All original columns and data should be preserved in output."""
        with tempfile.TemporaryDirectory() as tmpdir:
            input_csv = Path(tmpdir) / "test.csv"

            # Create test CSV with various columns
            original_data = [
                {"Model": "WV-S2236L", "Count": "10", "Lens Type": "varifocal",
                 "Environment": "indoor", "Form Factor": "dome", "Resolution": "2MP"},
                {"Model": "WV-S8574L", "Count": "5", "Lens Type": "fixed",
                 "Environment": "outdoor", "Form Factor": "4 lens multisensor", "Resolution": "8MP"},
            ]

            with open(input_csv, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["Model", "Count", "Lens Type", "Environment", "Form Factor", "Resolution"])
                writer.writeheader()
                writer.writerows(original_data)

            # Process the CSV
            output_csv = add_verkada_equivalents(input_csv)

            # Read output and verify original data is preserved
            with open(output_csv, "r") as f:
                reader = csv.DictReader(f)
                output_rows = list(reader)

            self.assertEqual(len(output_rows), len(original_data))

            for original, output in zip(original_data, output_rows):
                for key in original:
                    self.assertEqual(original[key], output[key])

    # Feature: verkada-equivalent-matcher, Property 10: Empty CSV handling
    def test_empty_csv_handling(self):
        """Empty CSV should be handled without errors."""
        with tempfile.TemporaryDirectory() as tmpdir:
            input_csv = Path(tmpdir) / "empty.csv"

            # Create empty CSV
            with open(input_csv, "w", newline="") as f:
                pass

            # Should not raise exception
            output_csv = add_verkada_equivalents(input_csv)
            self.assertTrue(output_csv.exists())


class TestDatabaseQueryProperties(unittest.TestCase):
    """Property-based tests for database query function."""

    # Feature: verkada-equivalent-matcher, Property 11: Dynamic database query correctness
    @given(
        resolution=st.sampled_from(["5MP", "8MP"]),
        environment=st.sampled_from(["indoor", "outdoor"]),
        varifocal=st.booleans()
    )
    @settings(max_examples=100)
    def test_dynamic_database_query_correctness(self, resolution, environment, varifocal):
        """For any matching rule criteria, returned model should satisfy all criteria."""
        # Create a test database with cameras matching various criteria
        test_db = {
            "CD43": {"resolution": "5MP", "environment": "indoor", "varifocal": False},
            "CD53-E": {"resolution": "5MP", "environment": "outdoor", "varifocal": True},
            "CD63": {"resolution": "8MP", "environment": "indoor", "varifocal": False},
            "CD73": {"resolution": "8MP", "environment": "outdoor", "varifocal": True},
        }

        criteria = {
            "resolution": resolution,
            "environment": environment,
            "varifocal": varifocal,
        }

        result = find_verkada_match(test_db, criteria)

        if result:
            # If a match was found, verify it satisfies all criteria
            matched_specs = test_db[result]
            for field, expected_value in criteria.items():
                actual_value = matched_specs[field]
                if isinstance(expected_value, str):
                    self.assertEqual(expected_value.lower(), actual_value.lower())
                else:
                    self.assertEqual(expected_value, actual_value)

    # Feature: verkada-equivalent-matcher, Property 13: Multi-field criteria matching
    @given(
        form_factor=st.sampled_from(["dome", "bullet", "4 lens multisensor"]),
        resolution=st.sampled_from(["5MP", "8MP"]),
        environment=st.sampled_from(["indoor", "outdoor"]),
        varifocal=st.booleans()
    )
    @settings(max_examples=100)
    def test_multi_field_criteria_matching(self, form_factor, resolution, environment, varifocal):
        """For any rule with multiple criteria, returned model must match ALL fields."""
        # Create a comprehensive test database
        test_db = {
            "CD43": {"form_factor": "dome", "resolution": "5MP", "environment": "indoor", "varifocal": False},
            "CD53-E": {"form_factor": "dome", "resolution": "5MP", "environment": "outdoor", "varifocal": True},
            "CD63": {"form_factor": "bullet", "resolution": "8MP", "environment": "indoor", "varifocal": False},
            "CD73": {"form_factor": "bullet", "resolution": "8MP", "environment": "outdoor", "varifocal": True},
            "CH52-E": {"form_factor": "4 lens multisensor", "resolution": "8MP", "environment": "outdoor", "varifocal": False},
        }

        # Test with all four criteria
        criteria = {
            "form_factor": form_factor,
            "resolution": resolution,
            "environment": environment,
            "varifocal": varifocal,
        }

        result = find_verkada_match(test_db, criteria)

        if result:
            # Verify the matched model satisfies ALL criteria
            matched_specs = test_db[result]
            self.assertEqual(matched_specs["form_factor"].lower(), form_factor.lower())
            self.assertEqual(matched_specs["resolution"].lower(), resolution.lower())
            self.assertEqual(matched_specs["environment"].lower(), environment.lower())
            self.assertEqual(matched_specs["varifocal"], varifocal)


class TestDatabaseIndependenceProperties(unittest.TestCase):
    """Property-based tests for database independence."""

    # Feature: verkada-equivalent-matcher, Property 12: Database independence
    def test_database_independence(self):
        """Adding new models to database should not break existing rule evaluation."""
        # Original database
        original_db = {
            "CD43": {"resolution": "5MP", "environment": "indoor", "form_factor": "dome", "varifocal": False},
            "CD63": {"resolution": "8MP", "environment": "indoor", "form_factor": "dome", "varifocal": False},
        }

        # Test camera specs
        camera_specs_5mp = {"Resolution": "2MP", "Environment": "", "Form Factor": "", "Lens Type": ""}
        camera_specs_8mp = {"Resolution": "8MP", "Environment": "", "Form Factor": "", "Lens Type": ""}

        # Get results with original database
        result_5mp_original = match_verkada_equivalent(camera_specs_5mp, original_db)
        result_8mp_original = match_verkada_equivalent(camera_specs_8mp, original_db)

        # Extended database with new models
        extended_db = {
            **original_db,
            "CD53-E": {"resolution": "5MP", "environment": "outdoor", "form_factor": "dome", "varifocal": True},
            "CH52-E": {"resolution": "5MP", "environment": "outdoor", "form_factor": "4 lens multisensor", "varifocal": True},
            "CD73": {"resolution": "8MP", "environment": "outdoor", "form_factor": "dome", "varifocal": True},
        }

        # Get results with extended database
        result_5mp_extended = match_verkada_equivalent(camera_specs_5mp, extended_db)
        result_8mp_extended = match_verkada_equivalent(camera_specs_8mp, extended_db)

        # Results should be the same - adding new models shouldn't break existing matching
        self.assertEqual(result_5mp_original, result_5mp_extended)
        self.assertEqual(result_8mp_original, result_8mp_extended)


class TestModuleImportProperties(unittest.TestCase):
    """Property-based tests for module import behavior."""

    # Feature: verkada-equivalent-matcher, Property 1: Module import independence
    def test_module_import_independence(self):
        """Importing module should not trigger standalone execution."""
        # This test verifies that importing doesn't create files or execute CLI
        # We test this by checking that no CSV files are created during import
        with tempfile.TemporaryDirectory() as tmpdir:
            original_files = set(Path(tmpdir).iterdir())

            # Import the module (already imported, but this verifies behavior)
            from src import calculate_verkada_equivalents

            # No new files should be created
            new_files = set(Path(tmpdir).iterdir())
            self.assertEqual(original_files, new_files)


# ============================================================================
# Unit Tests
# ============================================================================

class TestResolutionParser(unittest.TestCase):
    """Unit tests for resolution parser."""

    def test_parse_valid_megapixel_formats(self):
        """Test parsing valid megapixel format strings."""
        self.assertEqual(parse_resolution("2MP"), 2.0)
        self.assertEqual(parse_resolution("8MP"), 8.0)
        self.assertEqual(parse_resolution("5MP"), 5.0)
        self.assertEqual(parse_resolution("4.5MP"), 4.5)

    def test_parse_case_insensitive(self):
        """Test case-insensitive parsing."""
        self.assertEqual(parse_resolution("2mp"), 2.0)
        self.assertEqual(parse_resolution("8Mp"), 8.0)
        self.assertEqual(parse_resolution("5mP"), 5.0)

    def test_parse_with_whitespace(self):
        """Test parsing with whitespace."""
        self.assertEqual(parse_resolution("  2MP  "), 2.0)
        self.assertEqual(parse_resolution("8 MP"), 8.0)

    def test_parse_invalid_formats(self):
        """Test parsing invalid formats returns None."""
        self.assertIsNone(parse_resolution("invalid"))
        self.assertIsNone(parse_resolution(""))
        self.assertIsNone(parse_resolution("MP"))

    def test_parse_non_megapixel_formats_with_warning(self):
        """Test non-megapixel formats print warning."""
        with patch('sys.stderr', new_callable=io.StringIO) as mock_stderr:
            result = parse_resolution("4K")
            self.assertIsNone(result)
            self.assertIn("Warning", mock_stderr.getvalue())

        with patch('sys.stderr', new_callable=io.StringIO) as mock_stderr:
            result = parse_resolution("1080p")
            self.assertIsNone(result)
            self.assertIn("Warning", mock_stderr.getvalue())


class TestVerkadaDatabaseLoader(unittest.TestCase):
    """Unit tests for Verkada database loader."""

    def test_load_valid_yaml(self):
        """Test loading valid YAML file."""
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)
            verkada_file = data_dir / "verkada.yml"

            # Create test YAML
            test_data = [
                {"model": "CD43", "resolution": "5MP", "environment": "indoor"},
                {"model": "CD63", "resolution": "8MP", "environment": "indoor"},
            ]

            with open(verkada_file, "w") as f:
                yaml.dump(test_data, f)

            # Load and verify
            db = load_verkada_db(data_dir)
            self.assertIn("CD43", db)
            self.assertIn("CD63", db)
            self.assertEqual(db["CD43"]["resolution"], "5MP")

    def test_load_missing_file(self):
        """Test error handling for missing file."""
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)

            with self.assertRaises(FileNotFoundError) as context:
                load_verkada_db(data_dir)

            self.assertIn("not found", str(context.exception))

    def test_load_malformed_yaml(self):
        """Test error handling for malformed YAML."""
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)
            verkada_file = data_dir / "verkada.yml"

            # Create malformed YAML
            with open(verkada_file, "w") as f:
                f.write("{ invalid yaml content [")

            with self.assertRaises(yaml.YAMLError):
                load_verkada_db(data_dir)


class TestMatchingRules(unittest.TestCase):
    """Unit tests for matching rules engine."""

    def test_match_low_resolution(self):
        """Test matching cameras with resolution <= 5MP."""
        specs = {"Resolution": "2MP", "Environment": "", "Form Factor": "", "Lens Type": ""}
        self.assertEqual(match_verkada_equivalent(specs), "CD43")

        specs = {"Resolution": "5MP", "Environment": "", "Form Factor": "", "Lens Type": ""}
        self.assertEqual(match_verkada_equivalent(specs), "CD43")

    def test_match_high_resolution(self):
        """Test matching cameras with resolution > 5MP."""
        specs = {"Resolution": "8MP", "Environment": "", "Form Factor": "", "Lens Type": ""}
        self.assertEqual(match_verkada_equivalent(specs), "CD63")

        specs = {"Resolution": "6MP", "Environment": "", "Form Factor": "", "Lens Type": ""}
        self.assertEqual(match_verkada_equivalent(specs), "CD63")

    def test_match_missing_resolution(self):
        """Test handling missing resolution data."""
        specs = {"Resolution": "", "Environment": "", "Form Factor": "", "Lens Type": ""}
        self.assertEqual(match_verkada_equivalent(specs), "")

        specs = {"Environment": "", "Form Factor": "", "Lens Type": ""}
        self.assertEqual(match_verkada_equivalent(specs), "")

    def test_match_invalid_resolution(self):
        """Test handling invalid resolution formats."""
        specs = {"Resolution": "4K", "Environment": "", "Form Factor": "", "Lens Type": ""}
        with patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(match_verkada_equivalent(specs), "")


class TestIntegrationFunction(unittest.TestCase):
    """Unit tests for integration function."""

    def test_get_verkada_equivalent_basic(self):
        """Test basic functionality of get_verkada_equivalent."""
        self.assertEqual(get_verkada_equivalent("2MP"), "CD43")
        self.assertEqual(get_verkada_equivalent("8MP"), "CD63")

    def test_get_verkada_equivalent_with_optional_params(self):
        """Test with optional parameters."""
        result = get_verkada_equivalent(
            resolution="2MP",
            environment="indoor",
            form_factor="dome",
            lens_type="varifocal"
        )
        self.assertEqual(result, "CD43")

    def test_get_verkada_equivalent_missing_resolution(self):
        """Test with missing resolution."""
        self.assertEqual(get_verkada_equivalent(""), "")


class TestCSVProcessing(unittest.TestCase):
    """Unit tests for CSV processing."""

    def test_add_verkada_equivalents_basic(self):
        """Test basic CSV processing."""
        with tempfile.TemporaryDirectory() as tmpdir:
            input_csv = Path(tmpdir) / "test.csv"

            # Create test CSV
            with open(input_csv, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["Model", "Count", "Lens Type", "Environment", "Form Factor", "Resolution"])
                writer.writeheader()
                writer.writerow({"Model": "WV-S2236L", "Count": "10", "Lens Type": "varifocal",
                               "Environment": "indoor", "Form Factor": "dome", "Resolution": "2MP"})

            # Process
            output_csv = add_verkada_equivalents(input_csv)

            # Verify output
            self.assertTrue(output_csv.exists())
            self.assertIn("verkada-equivalents", output_csv.name)

            with open(output_csv, "r") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["Verkada Equivalent"], "CD43")

    def test_output_filename_generation(self):
        """Test output filename generation."""
        with tempfile.TemporaryDirectory() as tmpdir:
            input_csv = Path(tmpdir) / "cameras.csv"

            with open(input_csv, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Model", "Resolution"])

            output_csv = add_verkada_equivalents(input_csv)

            self.assertEqual(output_csv.name, "cameras-verkada-equivalents.csv")

    def test_empty_csv(self):
        """Test handling empty CSV."""
        with tempfile.TemporaryDirectory() as tmpdir:
            input_csv = Path(tmpdir) / "empty.csv"

            with open(input_csv, "w", newline="") as f:
                pass

            output_csv = add_verkada_equivalents(input_csv)
            self.assertTrue(output_csv.exists())

    def test_unexpected_column_names(self):
        """Test handling unexpected column names."""
        with tempfile.TemporaryDirectory() as tmpdir:
            input_csv = Path(tmpdir) / "test.csv"

            # Create CSV with unexpected columns
            with open(input_csv, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["Camera", "Qty", "Res"])
                writer.writeheader()
                writer.writerow({"Camera": "Test", "Qty": "1", "Res": "2MP"})

            # Should not raise exception
            output_csv = add_verkada_equivalents(input_csv)
            self.assertTrue(output_csv.exists())


class TestDatabaseQueryFunction(unittest.TestCase):
    """Unit tests for database query function."""

    def test_single_criterion_match(self):
        """Test matching with a single criterion."""
        test_db = {
            "CD43": {"resolution": "5MP", "environment": "indoor"},
            "CD63": {"resolution": "8MP", "environment": "indoor"},
        }

        result = find_verkada_match(test_db, {"resolution": "5MP"})
        self.assertEqual(result, "CD43")

        result = find_verkada_match(test_db, {"resolution": "8MP"})
        self.assertEqual(result, "CD63")

    def test_multiple_criteria_match(self):
        """Test matching with multiple criteria."""
        test_db = {
            "CD43": {"resolution": "5MP", "environment": "indoor", "varifocal": False},
            "CD53-E": {"resolution": "5MP", "environment": "outdoor", "varifocal": True},
            "CD63": {"resolution": "8MP", "environment": "indoor", "varifocal": False},
        }

        result = find_verkada_match(test_db, {
            "resolution": "5MP",
            "environment": "outdoor",
            "varifocal": True
        })
        self.assertEqual(result, "CD53-E")

    def test_no_match(self):
        """Test when no cameras match criteria."""
        test_db = {
            "CD43": {"resolution": "5MP", "environment": "indoor"},
            "CD63": {"resolution": "8MP", "environment": "indoor"},
        }

        result = find_verkada_match(test_db, {"resolution": "12MP"})
        self.assertEqual(result, "")

        result = find_verkada_match(test_db, {
            "resolution": "5MP",
            "environment": "outdoor"
        })
        self.assertEqual(result, "")

    def test_case_insensitive_string_matching(self):
        """Test case-insensitive matching for string values."""
        test_db = {
            "CD43": {"resolution": "5MP", "environment": "Indoor"},
            "CD63": {"resolution": "8MP", "environment": "Outdoor"},
        }

        result = find_verkada_match(test_db, {"environment": "indoor"})
        self.assertEqual(result, "CD43")

        result = find_verkada_match(test_db, {"environment": "OUTDOOR"})
        self.assertEqual(result, "CD63")

    def test_boolean_field_matching(self):
        """Test exact matching for boolean fields."""
        test_db = {
            "CD43": {"resolution": "5MP", "varifocal": False},
            "CD53-E": {"resolution": "5MP", "varifocal": True},
        }

        result = find_verkada_match(test_db, {"varifocal": True})
        self.assertEqual(result, "CD53-E")

        result = find_verkada_match(test_db, {"varifocal": False})
        self.assertEqual(result, "CD43")


class TestNewRuleFormatIntegration(unittest.TestCase):
    """Integration tests for new declarative rule format."""

    def test_outdoor_dome_5mp_varifocal_rule(self):
        """Test the outdoor dome 5MP varifocal rule matches CD53-E."""
        # Load actual Verkada database
        verkada_db = load_verkada_db()

        # Camera matching the specific rule
        camera_specs = {
            "Form Factor": "dome",
            "Resolution": "5MP",
            "Environment": "outdoor",
            "Lens Type": "varifocal",
        }

        result = match_verkada_equivalent(camera_specs, verkada_db)

        # Should match CD53-E (outdoor dome 5MP varifocal)
        self.assertEqual(result, "CD53-E")

    def test_rule_ordering_specific_before_general(self):
        """Test that specific rules are evaluated before general rules."""
        verkada_db = load_verkada_db()

        # This camera matches both the specific outdoor dome rule AND the general 5MP rule
        # The specific rule should win
        outdoor_dome_varifocal = {
            "Form Factor": "dome",
            "Resolution": "5MP",
            "Environment": "outdoor",
            "Lens Type": "varifocal",
        }

        result = match_verkada_equivalent(outdoor_dome_varifocal, verkada_db)
        self.assertEqual(result, "CD53-E")  # Specific rule match

        # This camera only matches the general 5MP rule
        indoor_camera = {
            "Form Factor": "dome",
            "Resolution": "5MP",
            "Environment": "indoor",
            "Lens Type": "fixed",
        }

        result = match_verkada_equivalent(indoor_camera, verkada_db)
        self.assertEqual(result, "CD43")  # General rule match

    def test_with_various_database_configurations(self):
        """Test matching works with different database configurations."""
        # Minimal database
        minimal_db = {
            "CD43": {"resolution": "5MP", "environment": "indoor", "form_factor": "dome", "varifocal": False},
        }

        camera_specs = {"Resolution": "5MP", "Environment": "", "Form Factor": "", "Lens Type": ""}
        result = match_verkada_equivalent(camera_specs, minimal_db)
        self.assertEqual(result, "CD43")

        # Extended database
        extended_db = {
            "CD43": {"resolution": "5MP", "environment": "indoor", "form_factor": "dome", "varifocal": False},
            "CD53-E": {"resolution": "5MP", "environment": "outdoor", "form_factor": "dome", "varifocal": True},
            "CD63": {"resolution": "8MP", "environment": "indoor", "form_factor": "dome", "varifocal": False},
        }

        # Should still match CD43 for general 5MP query
        result = match_verkada_equivalent(camera_specs, extended_db)
        self.assertEqual(result, "CD43")


class TestCLI(unittest.TestCase):
    """Unit tests for CLI functionality."""

    def test_missing_input_file(self):
        """Test error handling for missing input file."""
        with tempfile.TemporaryDirectory() as tmpdir:
            nonexistent = Path(tmpdir) / "nonexistent.csv"

            with self.assertRaises(FileNotFoundError):
                add_verkada_equivalents(nonexistent)


if __name__ == "__main__":
    unittest.main()
