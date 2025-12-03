#!/usr/bin/env python3
"""
Count Calculator Module

This module provides functionality to calculate camera model counts from CSV data
by deduplicating based on IP addresses and handling conflicts.

Can be used by multiple scripts to ensure consistent counting methodology.
"""

import sys
from collections import defaultdict
from typing import Dict, List, Tuple


def deduplicate_by_ip(rows: List[Dict], model_col: str, manufacturer_col: str, ip_col: str, accept_duplicate_ips: bool = False) -> Dict[Tuple[str, str], int]:
    """
    Groups rows by IP and handles deduplication with conflict detection.

    Args:
        rows: List of dictionaries representing CSV rows
        model_col: Name of the column containing model information
        manufacturer_col: Name of the column containing manufacturer information
        ip_col: Name of the column containing IP address information
        accept_duplicate_ips: If True, count all occurrences even when same IP has different models/manufacturers

    Returns:
        Dictionary mapping (model, manufacturer) tuples to their counts

    Raises:
        SystemExit: If conflicting data is found for the same IP address and accept_duplicate_ips is False
    """
    ip_groups = defaultdict(list)

    # Group rows by IP address
    for row in rows:
        ip = row.get(ip_col, "").strip()
        if ip:
            ip_groups[ip].append(row)

    # Process each IP group
    deduplicated = {}
    for ip, group in ip_groups.items():
        if len(group) == 1:
            # Single row for this IP
            row = group[0]
            model = row.get(model_col, "").strip()
            manufacturer = row.get(manufacturer_col, "").strip()
            if model and manufacturer:
                key = (model, manufacturer)
                deduplicated[key] = deduplicated.get(key, 0) + 1
        else:
            # Multiple rows for same IP - check for conflicts
            models = {row.get(model_col, "").strip() for row in group}
            manufacturers = {row.get(manufacturer_col, "").strip() for row in group}

            # Remove empty strings
            models.discard("")
            manufacturers.discard("")

            if len(models) > 1 or len(manufacturers) > 1:
                if accept_duplicate_ips:
                    # Count all occurrences when duplicates are accepted
                    print(f"Info: Duplicate IP {ip} found with different models/manufacturers - counting all occurrences")
                    for row in group:
                        model = row.get(model_col, "").strip()
                        manufacturer = row.get(manufacturer_col, "").strip()
                        if model and manufacturer:
                            key = (model, manufacturer)
                            deduplicated[key] = deduplicated.get(key, 0) + 1
                else:
                    print(f"Error: Conflicting data for IP {ip}")
                    print(f"  Models: {models}")
                    print(f"  Manufacturers: {manufacturers}")
                    print("Manual investigation required.")
                    sys.exit(1)
            else:
                # All rows have same model/manufacturer
                if models and manufacturers:
                    model = next(iter(models))
                    manufacturer = next(iter(manufacturers))
                    key = (model, manufacturer)
                    deduplicated[key] = deduplicated.get(key, 0) + len(group)

    return deduplicated


def calculate_model_counts(rows: List[Dict], model_col: str, manufacturer_col: str, ip_col: str, accept_duplicate_ips: bool = False) -> Dict[Tuple[str, str], int]:
    """
    Calculate counts for each unique model by deduplicating based on IP addresses.

    Args:
        rows: List of dictionaries representing CSV rows
        model_col: Name of the column containing model information
        manufacturer_col: Name of the column containing manufacturer information
        ip_col: Name of the column containing IP address information
        accept_duplicate_ips: If True, count all cameras even when IPs are duplicated across different models/manufacturers

    Returns:
        Dictionary mapping (model, manufacturer) tuples to their counts

    Raises:
        SystemExit: If conflicting data is found for the same IP address and accept_duplicate_ips is False
    """
    return deduplicate_by_ip(rows, model_col, manufacturer_col, ip_col, accept_duplicate_ips)
