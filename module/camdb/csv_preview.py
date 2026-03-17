#!/usr/bin/env python3
"""
CSV Preview Utility for fzf column selection.

This script previews CSV column data for interactive column selection with fzf.
"""

import csv
import sys
import itertools
import os
from pathlib import Path


def main():
    """Main function to preview CSV column data."""
    if len(sys.argv) < 3:
        print("Usage: csv_preview.py <column_name> <csv_path>")
        sys.exit(1)

    column_name = sys.argv[1]
    file_path = Path(sys.argv[2])

    if not column_name:
        print("Select a column to preview data")
        sys.exit(0)

    try:
        height = int(os.environ.get('FZF_PREVIEW_LINES', '20'))
        print(f"Data from column: {column_name}")
        print("-" * 40)

        if file_path.suffix.lower() == ".xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
            ws = wb.active
            rows_iter = ws.iter_rows(values_only=True)
            headers = [str(c) if c is not None else "" for c in next(rows_iter)]
            if column_name not in headers:
                print(f"Column '{column_name}' not found")
                wb.close()
                return
            col_idx = headers.index(column_name)
            for i, row in enumerate(itertools.islice(rows_iter, height)):
                value = row[col_idx] if row[col_idx] is not None else ""
                print(f"{i+1:3d}: {value}")
            wb.close()
        else:
            with open(file_path, encoding='utf-8-sig') as f:
                reader = csv.DictReader(f)
                for i, row in enumerate(itertools.islice(reader, height)):
                    value = row.get(column_name, "")
                    print(f"{i+1:3d}: {value}")

    except Exception as e:
        print(f"Error: {e}")


if __name__ == "__main__":
    main()
