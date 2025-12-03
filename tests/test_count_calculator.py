#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "hypothesis",
# ]
# ///
"""
Tests for count calculator module with duplicate IP handling.

Tests both unit tests and property-based tests for the count calculator functionality.
"""

import sys
import unittest
from pathlib import Path
from typing import Dict, List

from hypothesis import given, settings, strategies as st

# Add scripts/src to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from src.count_calculator import calculate_model_counts, deduplicate_by_ip


class TestCountCalculatorPropertyBased(unittest.TestCase):
    """Property-based tests for count calculator module."""

    @given(
        st.lists(
            st.tuples(
                st.text(min_size=1, max_size=20, alphabet=st.characters(blacklist_characters=[",", "\n"])),  # model
                st.text(min_size=1, max_size=20, alphabet=st.characters(blacklist_characters=[",", "\n"])),  # manufacturer
                st.text(min_size=7, max_size=15, alphabet=st.characters(whitelist_categories=("Nd", "P")))   # ip
            ),
            min_size=1,
            max_size=50
        )
    )
    @settings(max_examples=100)
    def test_property_1_duplicate_ip_counting_completeness(self, camera_data):
        """
        Feature: accept-duplicate-ips, Property 1: Duplicate IP counting completeness

        For any CSV data containing duplicate IP addresses with different models or manufacturers,
        when the accept_duplicate_ips flag is enabled, the count for each (model, manufacturer)
        pair should equal the number of rows with that combination, regardless of IP address duplication.

        Validates: Requirements 1.4, 3.3, 3.5
        """
        # Create rows with potential duplicate IPs
        rows = []
        expected_counts = {}

        for model, manufacturer, ip in camera_data:
            # Only process if all fields are non-empty after stripping
            model_stripped = model.strip()
            manufacturer_stripped = manufacturer.strip()
            ip_stripped = ip.strip()

            if not (model_stripped and manufacturer_stripped and ip_stripped):
                continue

            row = {
                "Model": model,
                "Manufacturer": manufacturer,
                "IP Address": ip
            }
            rows.append(row)

            # Track expected counts using stripped values (as the calculator does)
            key = (model_stripped, manufacturer_stripped)
            expected_counts[key] = expected_counts.get(key, 0) + 1

        # Calculate with accept_duplicate_ips=True
        result = calculate_model_counts(
            rows,
            "Model",
            "Manufacturer",
            "IP Address",
            accept_duplicate_ips=True
        )

        # Verify each (model, manufacturer) count matches expected
        self.assertEqual(result, expected_counts)

    @given(
        st.lists(
            st.tuples(
                st.text(min_size=1, max_size=20, alphabet=st.characters(blacklist_characters=[",", "\n"])),  # model
                st.text(min_size=1, max_size=20, alphabet=st.characters(blacklist_characters=[",", "\n"])),  # manufacturer
            ),
            min_size=1,
            max_size=50,
            unique=True
        )
    )
    @settings(max_examples=100)
    def test_property_2_non_duplicate_behavior_invariance(self, camera_data):
        """
        Feature: accept-duplicate-ips, Property 2: Non-duplicate behavior invariance

        For any CSV data containing no duplicate IP addresses, the model counts returned
        should be identical whether accept_duplicate_ips is True or False.

        Validates: Requirements 3.4
        """
        # Create rows with unique IPs
        rows = []
        for idx, (model, manufacturer) in enumerate(camera_data):
            row = {
                "Model": model,
                "Manufacturer": manufacturer,
                "IP Address": f"192.168.1.{idx % 255}"  # Ensure unique IPs
            }
            rows.append(row)

        # Calculate with both flag values
        result_without_flag = calculate_model_counts(
            rows,
            "Model",
            "Manufacturer",
            "IP Address",
            accept_duplicate_ips=False
        )

        result_with_flag = calculate_model_counts(
            rows,
            "Model",
            "Manufacturer",
            "IP Address",
            accept_duplicate_ips=True
        )

        # Verify counts are identical
        self.assertEqual(result_without_flag, result_with_flag)


class TestCountCalculatorEdgeCases(unittest.TestCase):
    """Unit tests for count calculator edge cases."""

    def test_single_model_with_duplicate_ips_same_model_manufacturer(self):
        """Test that same model/manufacturer with duplicate IPs counts all occurrences."""
        rows = [
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.100"},
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.100"},
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.100"},
        ]

        result = calculate_model_counts(
            rows,
            "Model",
            "Manufacturer",
            "IP Address",
            accept_duplicate_ips=True
        )

        # Should count all 3 occurrences
        self.assertEqual(result[("Camera-A", "Vendor-X")], 3)

    def test_mixed_duplicates_different_counts_per_model(self):
        """Test mixed duplicates where same IP appears with different models at different frequencies."""
        rows = [
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.1"},
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.1"},
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": "192.168.1.1"},
            {"Model": "Camera-B", "Manufacturer": "Vendor-Y", "IP Address": "192.168.1.1"},
            {"Model": "Camera-B", "Manufacturer": "Vendor-Y", "IP Address": "192.168.1.1"},
        ]

        result = calculate_model_counts(
            rows,
            "Model",
            "Manufacturer",
            "IP Address",
            accept_duplicate_ips=True
        )

        # Should count Model-A: 3, Model-B: 2
        self.assertEqual(result[("Camera-A", "Vendor-X")], 3)
        self.assertEqual(result[("Camera-B", "Vendor-Y")], 2)

    def test_empty_ip_addresses_are_ignored(self):
        """Test that rows with empty IP addresses are still ignored."""
        rows = [
            {"Model": "Camera-A", "Manufacturer": "Vendor-X", "IP Address": ""},
            {"Model": "Camera-B", "Manufacturer": "Vendor-Y", "IP Address": "192.168.1.100"},
            {"Model": "Camera-C", "Manufacturer": "Vendor-Z", "IP Address": "   "},  # Whitespace only
        ]

        result = calculate_model_counts(
            rows,
            "Model",
            "Manufacturer",
            "IP Address",
            accept_duplicate_ips=True
        )

        # Only Camera-B should be counted
        self.assertEqual(len(result), 1)
        self.assertEqual(result[("Camera-B", "Vendor-Y")], 1)

    def test_conflicting_data_without_flag_raises_error(self):
        """Test that conflicting data without flag still causes error."""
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

    def test_conflicting_data_with_flag_succeeds(self):
        """Test that conflicting data with flag enabled succeeds."""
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

        # Both should be counted
        self.assertEqual(result[("Camera-A", "Vendor-X")], 1)
        self.assertEqual(result[("Camera-B", "Vendor-Y")], 1)


if __name__ == "__main__":
    unittest.main()
