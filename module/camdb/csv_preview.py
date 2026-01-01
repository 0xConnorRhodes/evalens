#!/usr/bin/env python3
"""
CSV Preview Utility for fzf column selection.

This script previews CSV column data for interactive column selection with fzf.
"""

import csv
import sys
import itertools
import os


def main():
    """Main function to preview CSV column data."""
    if len(sys.argv) < 3:
        print("Usage: csv_preview.py <column_name> <csv_path>")
        sys.exit(1)

    column_name = sys.argv[1]
    csv_path = sys.argv[2]

    if not column_name:
        print("Select a column to preview data")
        sys.exit(0)

    try:
        with open(csv_path, encoding='utf-8-sig') as f:
            reader = csv.DictReader(f)
            height = int(os.environ.get('FZF_PREVIEW_LINES', '20'))

            print(f"Data from column: {column_name}")
            print("-" * 40)

            for i, row in enumerate(itertools.islice(reader, height)):
                value = row.get(column_name, "")
                print(f"{i+1:3d}: {value}")

    except Exception as e:
        print(f"Error: {e}")


if __name__ == "__main__":
    main()
