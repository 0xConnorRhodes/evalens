import argparse
import sys
from pathlib import Path

import argcomplete
import openpyxl
import yaml
from pymongo import MongoClient

from modules.config import load_config
from modules.review import cmd_review

MONGO_URI = load_config()["mongodb"]["uri"]


def load_manufacturer_config():
    config_path = Path(__file__).parent / "config" / "manufacturer_names.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def match_manufacturer(text, config):
    text_stripped = text.strip()
    text_lower = text_stripped.lower()
    candidates = []
    for key, info in config.items():
        names = [info["name"]] + info.get("alternate_names", [])
        for name in names:
            name_lower = name.lower()
            if text_lower.startswith(name_lower):
                remaining = text_stripped[len(name) :].strip()
                candidates.append((len(name), key, remaining))
    if candidates:
        candidates.sort(key=lambda x: -x[0])
        return candidates[0][1], candidates[0][2]
    return None, text_stripped


def display_table(headers, data_rows, n=3):
    col_count = len(headers)
    label_w = max(len(str(h or "")) for h in headers) + 5
    sample_rows = data_rows[:n]

    for idx, row in enumerate(sample_rows):
        if idx > 0:
            print()
        print(f"--- Row {idx + 1} ---")
        for i in range(col_count):
            val = str(row[i] or "") if i < len(row) else ""
            header_label = f"{i + 1}: {headers[i] or ''}"
            print(f"  {header_label:<{label_w}}  {val}")

    total = len(data_rows)
    if total > n:
        print(f"\n  ... ({total - n} more rows)")


def cmd_research(args, coll=None):
    config = load_manufacturer_config()

    wb = openpyxl.load_workbook(args.spreadsheet, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    if not rows:
        print("Error: spreadsheet is empty")
        sys.exit(1)

    headers = [str(h or "").strip() for h in rows[0]]
    data_rows = rows[1:]

    print()
    display_table(headers, data_rows)
    print()

    combined = (
        input("Is there a combined manufacturer and model column? [y/n]: ")
        .strip()
        .lower()
    )
    if combined in ("y", "yes"):
        col_num = input("Select column number for manufacturer/model: ").strip()
        mfr_col = int(col_num) - 1
        model_col = None
    else:
        mfr_col = int(input("Select column number for manufacturer: ").strip()) - 1
        model_col = int(input("Select column number for model: ").strip()) - 1

    cameras = {}
    unmatched = set()

    for row in data_rows:
        if model_col is None:
            raw = str(row[mfr_col] or "").strip()
            if not raw:
                continue
            manufacturer, model = match_manufacturer(raw, config)
            if manufacturer is None:
                unmatched.add(raw)
                continue
        else:
            raw_mfr = str(row[mfr_col] or "").strip()
            raw_model = str(row[model_col] or "").strip()
            if not raw_mfr or not raw_model:
                continue
            manufacturer, _ = match_manufacturer(raw_mfr, config)
            if manufacturer is None:
                unmatched.add(raw_mfr)
                continue
            model = raw_model

        if model:
            cameras[(manufacturer, model)] = True

    if unmatched:
        print(f"\nError: could not match manufacturers for:")
        for u in sorted(unmatched):
            print(f"  {u}")
        sys.exit(1)

    print(f"\nFound {len(cameras)} unique cameras:")
    for mfr, model in sorted(cameras):
        print(f"  {mfr} {model}")

    owns_client = coll is None
    if owns_client:
        client = MongoClient(MONGO_URI)
        coll = client["camdb"]["cameras"]

    spec = args.spec
    new_cameras = []
    existing_missing_spec = []
    existing_has_spec = []

    for mfr, model in sorted(cameras):
        existing = coll.find_one({"manufacturer": mfr, "model": model})
        if existing is None:
            new_cameras.append((mfr, model))
        elif spec not in existing or existing.get(spec) is None:
            existing_missing_spec.append((mfr, model))
        else:
            existing_has_spec.append((mfr, model))

    if existing_has_spec:
        print(f"\n{len(existing_has_spec)} cameras already have '{spec}':")
        for mfr, model in existing_has_spec:
            print(f"  {mfr} {model}")

    if existing_missing_spec:
        print(f"\n{len(existing_missing_spec)} cameras exist but lack '{spec}':")
        for mfr, model in existing_missing_spec:
            print(f"  {mfr} {model}")

    dry_run = getattr(args, "dry_run", False)
    to_research = []

    if new_cameras:
        print(f"\n{len(new_cameras)} cameras not in database (will be added):")
        for mfr, model in new_cameras:
            print(f"  {mfr} {model}")
        if not dry_run:
            for mfr, model in new_cameras:
                coll.insert_one(
                    {
                        "manufacturer": mfr,
                        "model": model,
                        "status": "research",
                    }
                )
        to_research.extend(new_cameras)

    if existing_missing_spec:
        print(
            f"\n{len(existing_missing_spec)} cameras exist but lack '{spec}' (will be flagged):"
        )
        for mfr, model in existing_missing_spec:
            print(f"  {mfr} {model}")
        if not dry_run:
            for mfr, model in existing_missing_spec:
                coll.update_one(
                    {"manufacturer": mfr, "model": model},
                    {"$set": {"status": "research"}},
                )
        to_research.extend(existing_missing_spec)

    if to_research:
        if dry_run:
            print(
                f"\n[DRY RUN] {len(to_research)} cameras would be marked with status='research'"
            )
        else:
            print(f"\n{len(to_research)} cameras marked with status='research'")

    if owns_client:
        client.close()


def main():
    parser = argparse.ArgumentParser(prog="camdb")
    subparsers = parser.add_subparsers(dest="command")

    research_parser = subparsers.add_parser(
        "research", help="Research camera specs from a spreadsheet"
    )
    research_parser.add_argument(
        "--spec", required=True, help="Spec field to research (e.g. resolution)"
    )
    research_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be changed without writing to the database",
    )
    research_parser.add_argument("spreadsheet", help="Path to spreadsheet file")

    subparsers.add_parser("review", help="Audit cameras marked for review")

    argcomplete.autocomplete(parser)

    args = parser.parse_args()

    if args.command == "research":
        cmd_research(args)
    elif args.command == "review":
        cmd_review(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
