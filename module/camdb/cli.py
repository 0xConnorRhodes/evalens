"""
Sync camdb from a VMS export CSV.

Steps:
  1. Select manufacturer, model, and IP columns via fzf
  2. Deduplicate rows by IP
  3. Download fresh HCL -> working_files/verkada_hcl.csv
  4. Add models missing from database
  5. Update all entries from HCL
  6. Generate research sheet in cwd
"""

import argparse
import contextlib
import csv
import os
import shlex
import subprocess
import sys
import termios
from pathlib import Path

from iterfzf import iterfzf

from meta_db.hcl_downloader import download_hcl
from meta_db.hcl_parser import load_hcl_csv
from meta_db.manufacturer_map import load_mappings
from meta_db.mongo_db import load_as_lookup, load_entries, save_entries
from meta_db.model_merger import (
    find_missing_models,
    add_missing_models,
    find_unknown_manufacturers,
    create_manufacturer_file,
    add_alternate_name,
)
from meta_db.hcl_updater import update_all_from_hcl
from meta_db.research_sheet import deduplicate_by_ip, generate_research_sheet


@contextlib.contextmanager
def _restore_tty():
    """Save and restore terminal settings around subprocess-based code."""
    fd = sys.stdin.fileno() if sys.stdin.isatty() else None
    saved = termios.tcgetattr(fd) if fd is not None else None
    try:
        yield
    finally:
        if fd is not None and saved is not None:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, saved)
            except Exception:
                pass


class Tee:
    """Write to both a stream and a file simultaneously."""

    def __init__(self, stream, file):
        self._stream = stream
        self._file = file

    def write(self, data):
        self._stream.write(data)
        self._file.write(data)
        self._file.flush()

    def flush(self):
        self._stream.flush()
        self._file.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


PROJECT_ROOT = Path(__file__).parent.parent.parent
DATA_DIR = PROJECT_ROOT / "data"
HCL_PATH = PROJECT_ROOT / "working_files" / "verkada_hcl.csv"


def read_input_file(path: Path) -> tuple[list[str], list[dict]]:
    """Read headers and rows from a CSV or XLSX file."""
    if path.suffix.lower() == ".xlsx":
        import openpyxl

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        headers = [str(c) if c is not None else "" for c in next(rows_iter)]
        rows = [
            dict(zip(headers, (str(c) if c is not None else "" for c in row)))
            for row in rows_iter
        ]
        wb.close()
        return headers, rows
    else:
        with open(path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
            rows = list(reader)
        return list(headers), rows


def _known_manufacturer_names(data_dir: Path) -> set[str]:
    """Return a flat set of all canonical + alternate manufacturer names, lower-cased."""
    mappings = load_mappings(data_dir)
    return set(mappings.keys())


def detect_combined_make_model(
    values: list[str], known_manufacturers: set[str], threshold: float = 0.5
) -> bool:
    """Return True if >= threshold of non-empty values start with a known manufacturer name."""
    non_empty = [v for v in values if v and v.strip()]
    if not non_empty:
        return False
    count = sum(
        1 for v in non_empty if v.split(" ", 1)[0].lower() in known_manufacturers
    )
    return count / len(non_empty) >= threshold


def split_make_model(value: str) -> tuple[str, str]:
    """Split 'Axis P3738-PLE' into ('Axis', 'P3738-PLE') using partition on first space."""
    first, _, rest = value.partition(" ")
    return first.strip(), rest.strip()


def _prompt_combined_make_model(column: str, values: list[str]) -> bool:
    """Prompt the user to confirm a combined make/model column. Returns True on 'y'."""
    print(f'\nPotential combined make/model detected in column: "{column}"')
    non_empty = [v for v in values if v and v.strip()]
    for i, v in enumerate(non_empty[:10], 1):
        print(f"  {i}: {v}")
    try:
        answer = input("Is this a combined make/model column? [y/N]: ").strip()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in ("y", "Y")


def _select_column(headers: list[str], prompt: str, csv_path: Path) -> str | None:
    current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
    os.environ["FZF_DEFAULT_OPTS"] = (
        f"{current_opts} --layout=reverse --preview-window=right:40%"
    )
    script_path = Path(__file__).parent / "csv_preview.py"
    preview_cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(script_path))} {{}} {shlex.quote(str(csv_path.resolve()))}"
    try:
        return iterfzf(headers, prompt=prompt, preview=preview_cmd)
    except KeyboardInterrupt:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync camdb from a VMS export CSV.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # --- research subcommand ---
    research_parser = subparsers.add_parser(
        "research", help="Run the main research workflow"
    )
    research_parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    research_parser.add_argument(
        "--update",
        metavar="TOPICS",
        help="Research camera specs using AI agents. Comma-separated topics: resolution, onvif (e.g. --update onvif,resolution)",
    )
    research_parser.add_argument(
        "--user",
        action="store_true",
        help="Interactive mode: user supplies datasheet URLs, AI extracts concurrently",
    )
    research_parser.add_argument(
        "--browser",
        action="store_true",
        help="Open a Chrome tab with a Google search for each camera's datasheet",
    )
    research_parser.add_argument(
        "--open",
        action="store_true",
        help="Open the research sheet after generating it",
    )
    research_parser.add_argument(
        "--log",
        type=Path,
        metavar="FILE",
        help="Save all output to FILE in addition to printing to terminal",
    )
    research_parser.add_argument(
        "--manufacturer",
        metavar="COLUMN",
        help="Manufacturer column name (skips interactive selection)",
    )
    research_parser.add_argument(
        "--model",
        metavar="COLUMN",
        help="Model column name (skips interactive selection)",
    )
    research_parser.add_argument(
        "--ip-address",
        metavar="COLUMN",
        help="IP address column name, or 'None' to skip IP deduplication",
    )
    research_parser.add_argument(
        "--datasheet-report",
        action="store_true",
        help="Print a report of how many cameras have a datasheet in the DB",
    )
    research_parser.add_argument(
        "--add-missing-datasheets",
        action="store_true",
        help="Interactively add datasheets for models missing them in the DB",
    )

    # --- streamsheet subcommand ---
    streamsheet_parser = subparsers.add_parser(
        "streamsheet", help="Generate a BOM CSV from a stream sheet"
    )
    streamsheet_parser.add_argument(
        "input_csv", type=Path, help="Path to input CSV file"
    )
    streamsheet_parser.add_argument(
        "--manufacturer",
        metavar="COLUMN",
        help="Manufacturer column name (skips interactive selection)",
    )
    streamsheet_parser.add_argument(
        "--model",
        metavar="COLUMN",
        help="Model column name (skips interactive selection)",
    )
    streamsheet_parser.add_argument(
        "--open",
        action="store_true",
        help="Open the streamsheet after generating it",
    )
    streamsheet_parser.add_argument(
        "--log",
        type=Path,
        metavar="FILE",
        help="Save all output to FILE in addition to printing to terminal",
    )
    streamsheet_parser.add_argument(
        "--unknown-cam-stream-units",
        type=int,
        choices=[1, 2],
        metavar="{1,2}",
        help="Stream units value to use for cameras with no resolution data in camdb",
    )

    args = parser.parse_args()

    log_file = None
    if args.log:
        log_file = open(args.log, "w", encoding="utf-8")
        sys.stdout = Tee(sys.stdout, log_file)
        sys.stderr = Tee(sys.stderr, log_file)

    try:
        if args.command == "streamsheet":
            input_csv: Path = args.input_csv
            if not input_csv.exists():
                print(f"Error: {input_csv} does not exist.")
                sys.exit(1)
            headers, rows = read_input_file(input_csv)

            combined_col = None
            if not args.manufacturer and not args.model:
                known_mfrs = _known_manufacturer_names(DATA_DIR)
                for col in headers:
                    col_values = [row.get(col, "") for row in rows]
                    if detect_combined_make_model(col_values, known_mfrs):
                        if _prompt_combined_make_model(col, col_values):
                            combined_col = col
                            break

            if combined_col:
                for row in rows:
                    mfr, mdl = split_make_model(row.get(combined_col, ""))
                    row["__manufacturer"] = mfr
                    row["__model"] = mdl
                headers = headers + ["__manufacturer", "__model"]
                manufacturer_col = "__manufacturer"
                model_col = "__model"
            else:
                manufacturer_col = args.manufacturer or _select_column(
                    headers, "Select Manufacturer Column: ", input_csv
                )
                if not manufacturer_col:
                    print("No manufacturer column selected. Exiting.")
                    sys.exit(1)
                model_col = args.model or _select_column(
                    headers, "Select Model Column: ", input_csv
                )
                if not model_col:
                    print("No model column selected. Exiting.")
                    sys.exit(1)
            _generate_bom(
                rows,
                headers,
                manufacturer_col,
                model_col,
                input_csv.stem,
                DATA_DIR,
                args.unknown_cam_stream_units,
            )
            if args.open:
                output_path = Path.cwd() / f"{input_csv.stem}-streamsheet.xlsx"
                subprocess.run(["open", str(output_path)])
        else:
            _run(args)
    finally:
        if log_file:
            sys.stdout = sys.stdout._stream
            sys.stderr = sys.stderr._stream
            log_file.close()


def _print_datasheet_report(model_counts: dict, data_dir: Path) -> None:
    mappings = load_mappings(data_dir)
    have: list[tuple[str, str]] = []
    missing: list[tuple[str, str]] = []

    for model, manufacturer in model_counts:
        manufacturer_key = mappings.get(
            manufacturer.lower()
        ) or manufacturer.lower().replace(" ", "_")
        lookup = load_as_lookup(manufacturer_key)
        entry = lookup.get(model)
        if entry and entry.get("datasheet"):
            have.append((manufacturer, model))
        else:
            missing.append((manufacturer, model))

    total = len(have) + len(missing)
    have_pct = len(have) / total * 100 if total else 0
    miss_pct = len(missing) / total * 100 if total else 0

    print("\nDatasheet Report")
    print("================")
    print(f"Total unique models: {total}")
    print(f"Have datasheet:      {len(have)} ({have_pct:.0f}%)")
    print(f"Missing datasheet:   {len(missing)} ({miss_pct:.0f}%)")

    if missing:
        print("\nMissing datasheets:")
        by_mfg: dict[str, list[str]] = {}
        for manufacturer, model in missing:
            by_mfg.setdefault(manufacturer, []).append(model)
        for manufacturer in sorted(by_mfg):
            print(f"  {manufacturer}: {', '.join(sorted(by_mfg[manufacturer]))}")


def _add_missing_datasheets(model_counts: dict, data_dir: Path) -> None:
    mappings = load_mappings(data_dir)
    missing = []

    for model, manufacturer in model_counts:
        manufacturer_key = mappings.get(
            manufacturer.lower()
        ) or manufacturer.lower().replace(" ", "_")
        lookup = load_as_lookup(manufacturer_key)
        entry = lookup.get(model)
        if not (entry and entry.get("datasheet")):
            missing.append((manufacturer, model, manufacturer_key))

    if not missing:
        print("No missing datasheets found.")
        return

    print(
        f"\n{len(missing)} models missing datasheets. Enter URL, blank to skip, 'q' to quit.\n"
    )

    for i, (manufacturer, model, manufacturer_key) in enumerate(missing, 1):
        print(f"[{i}/{len(missing)}] {manufacturer} — {model}")
        try:
            url = input("  Datasheet URL: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            return

        if url.lower() == "q":
            print("Exiting.")
            return
        if not url:
            continue

        entries = load_entries(manufacturer_key)
        for entry in entries:
            if entry.get("model") == model:
                entry["datasheet"] = url
                break
        save_entries(manufacturer_key, entries)
        print("  Saved.")


def _parse_mp(resolution: str) -> float | None:
    if not resolution:
        return None
    s = str(resolution).strip().upper()
    if s == "4K":
        return 8.3
    if s.endswith("MP"):
        try:
            return float(s[:-2])
        except ValueError:
            return None
    return None


ENRICHMENT_COLS = [
    "Resolution",
    "Stream Units",
    "ONVIF-S",
    "On Verkada HCL",
    "Known Compatible",
]


def _lookup_camera_fields(
    manufacturer, model, mappings, data_dir, unknown_cam_stream_units=None
):
    if not manufacturer or not model:
        return {
            "Resolution": "",
            "Stream Units": unknown_cam_stream_units or "",
            "ONVIF-S": False,
            "On Verkada HCL": False,
            "Known Compatible": False,
        }
    manufacturer_key = mappings.get(
        manufacturer.lower()
    ) or manufacturer.lower().replace(" ", "_")
    lookup = load_as_lookup(manufacturer_key)
    entry = lookup.get(model)
    if not entry:
        return {
            "Resolution": "Unknown",
            "Stream Units": unknown_cam_stream_units or "",
            "ONVIF-S": False,
            "On Verkada HCL": False,
            "Known Compatible": False,
        }
    resolution = entry.get("resolution", "")
    mp = _parse_mp(resolution)
    stream_units = (
        (unknown_cam_stream_units if unknown_cam_stream_units is not None else "")
        if mp is None
        else (1 if mp <= 5 else 2)
    )
    onvif_s = "S" in (entry.get("onvif_profile") or [])
    on_hcl = bool((entry.get("verkada_hcl") or {}).get("listed"))
    known_compatible = onvif_s or on_hcl
    return {
        "Resolution": resolution,
        "Stream Units": stream_units,
        "ONVIF-S": onvif_s,
        "On Verkada HCL": on_hcl,
        "Known Compatible": known_compatible,
    }


CHECKBOX_COLS = {"ONVIF-S", "On Verkada HCL", "Known Compatible"}


def _generate_bom(
    rows,
    headers,
    manufacturer_col,
    model_col,
    input_stem,
    data_dir,
    unknown_cam_stream_units=None,
):
    import xlsxwriter

    mappings = load_mappings(data_dir)
    output_path = Path.cwd() / f"{input_stem}-streamsheet.xlsx"
    out_headers = headers + ENRICHMENT_COLS

    wb = xlsxwriter.Workbook(str(output_path))
    ws = wb.add_worksheet()
    checkbox_fmt = wb.add_format({"checkbox": True})

    for col_idx, name in enumerate(out_headers):
        ws.write(0, col_idx, name)

    for row_idx, row in enumerate(rows, start=1):
        manufacturer = row.get(manufacturer_col, "").strip()
        model = row.get(model_col, "").strip()
        fields = _lookup_camera_fields(
            manufacturer, model, mappings, data_dir, unknown_cam_stream_units
        )
        merged = {**row, **fields}
        for col_idx, field in enumerate(out_headers):
            value = merged.get(field, "")
            if field in CHECKBOX_COLS:
                ws.write_boolean(row_idx, col_idx, bool(value), checkbox_fmt)
            else:
                ws.write(row_idx, col_idx, value)

    wb.close()
    print(f"Streamsheet written to {output_path} ({len(rows)} rows)")


def _run(args) -> None:
    input_csv: Path = args.input_csv
    if not input_csv.exists():
        print(f"Error: {input_csv} does not exist.")
        sys.exit(1)

    # --- Step 1: Select columns ---
    headers, rows = read_input_file(input_csv)

    combined_col = None
    if not args.manufacturer and not args.model:
        known_mfrs = _known_manufacturer_names(DATA_DIR)
        for col in headers:
            col_values = [row.get(col, "") for row in rows]
            if detect_combined_make_model(col_values, known_mfrs):
                if _prompt_combined_make_model(col, col_values):
                    combined_col = col
                    break

    if combined_col:
        for row in rows:
            mfr, mdl = split_make_model(row.get(combined_col, ""))
            row["__manufacturer"] = mfr
            row["__model"] = mdl
        headers = headers + ["__manufacturer", "__model"]
        manufacturer_col = "__manufacturer"
        model_col = "__model"
    else:
        if args.manufacturer:
            manufacturer_col = args.manufacturer
        else:
            manufacturer_col = _select_column(
                headers, "Select Manufacturer Column: ", input_csv
            )
        if not manufacturer_col:
            print("No manufacturer column selected. Exiting.")
            sys.exit(1)

        if args.model:
            model_col = args.model
        else:
            model_col = _select_column(headers, "Select Model Column: ", input_csv)
        if not model_col:
            print("No model column selected. Exiting.")
            sys.exit(1)

    if args.ip_address is not None:
        ip_col = None if args.ip_address.lower() == "none" else args.ip_address
    else:
        ip_col = next((h for h in headers if h.lower() == "ip address"), None)
        if ip_col:
            print(f"Auto-detected IP column: {ip_col}")
        else:
            ip_col = _select_column(
                headers, "Select IP Address Column (Esc to skip): ", input_csv
            )

    # --- Step 1b: Resolve unknown manufacturers ---
    unknown = find_unknown_manufacturers(rows, manufacturer_col, DATA_DIR)
    if unknown:
        existing_stems = sorted(set(load_mappings(DATA_DIR).values()))
        for csv_name, suggested_stem in unknown:
            options = [f"[create new entry for {csv_name}]"] + existing_stems
            current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
            os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse"
            try:
                choice = iterfzf(
                    options,
                    prompt=f"Unknown manufacturer '{csv_name}' — create entry or map to existing: ",
                )
            except KeyboardInterrupt:
                choice = None
            if choice is None:
                print(f"Skipping '{csv_name}'.")
            elif choice.startswith("[create new entry"):
                raw = input(
                    f"Manufacturer key for '{csv_name}' [{suggested_stem}]: "
                ).strip()
                stem = raw.lower().replace(" ", "_") if raw else suggested_stem
                create_manufacturer_file(csv_name, stem, DATA_DIR)
                print(f"Registered '{csv_name}' as '{stem}'.")
            else:
                add_alternate_name(csv_name, choice, DATA_DIR)
                print(f"Added '{csv_name}' as alternate name for '{choice}'.")

    # --- Step 2: Deduplicate by IP (or count rows directly) ---
    if ip_col:
        model_counts = deduplicate_by_ip(rows, model_col, manufacturer_col, ip_col)
    else:
        from collections import Counter

        model_counts = dict(
            Counter(
                (row.get(model_col, "").strip(), row.get(manufacturer_col, "").strip())
                for row in rows
                if row.get(model_col, "").strip()
                and row.get(manufacturer_col, "").strip()
            )
        )
    print(
        f"\nFound {len(model_counts)} unique camera models across {sum(model_counts.values())} units"
    )

    if args.datasheet_report:
        _print_datasheet_report(model_counts, DATA_DIR)
        return

    if args.add_missing_datasheets:
        _add_missing_datasheets(model_counts, DATA_DIR)
        return

    # --- Step 3: Download fresh HCL ---
    print(f"\nDownloading HCL to {HCL_PATH}...")
    download_hcl(HCL_PATH)

    # --- Step 4: Add missing models ---
    print("\nChecking for models missing from database...")
    missing = find_missing_models(rows, manufacturer_col, model_col, DATA_DIR)

    if missing:
        total = sum(len(m) for _, (_, m) in missing.items())
        print(f"Found {total} missing models:")
        for mfg, (_, models) in missing.items():
            print(f"  {mfg}: {', '.join(models)}")
        add_missing_models(missing, DATA_DIR)
        print("Done adding missing models.")
    else:
        print("No missing models found.")

    # --- Step 5: Update all entries from HCL ---
    print("\nUpdating database from HCL...")
    mappings = load_mappings(DATA_DIR)
    hcl_data = load_hcl_csv(HCL_PATH, mappings)
    matched, total = update_all_from_hcl(hcl_data)
    print(
        f"\nHCL update complete: {matched}/{total} cameras matched ({matched / total * 100:.1f}%)"
        if total
        else "\nNo cameras processed."
    )

    # --- Step 6: Generate research sheet ---
    output_path = Path.cwd() / f"{input_csv.stem}-research_sheet.xlsx"
    print(f"\nGenerating research sheet -> {output_path}")
    generate_research_sheet(model_counts, DATA_DIR, output_path)
    print("Done.")
    if args.open:
        subprocess.run(["open", str(output_path)])

    # --- Step 7: Research camera specs ---
    if args.update and args.user:
        topics = [t.strip() for t in args.update.split(",")]
        if len(topics) != 1 or topics[0] not in {"resolution", "onvif"}:
            print(
                "Error: --user requires exactly one valid topic (resolution or onvif)"
            )
            sys.exit(1)
        with _restore_tty():
            from meta_db.researcher import run_research_user

            run_research_user(
                model_counts, DATA_DIR, topic=topics[0], browser_search=args.browser
            )
    elif args.update:
        topics = [t.strip() for t in args.update.split(",")]
        valid = {"resolution", "onvif"}
        invalid = set(topics) - valid
        if invalid:
            print(
                f"Error: unknown update topic(s): {', '.join(sorted(invalid))}. Valid: {', '.join(sorted(valid))}"
            )
            sys.exit(1)
        with _restore_tty():
            if "resolution" in topics:
                print("\nResearching camera specs...")
                from meta_db.researcher import run_research

                run_research(model_counts, DATA_DIR)
                print("Research complete.")
            if "onvif" in topics:
                print("\nResearching ONVIF Profile S support...")
                from meta_db.researcher import run_research_onvif

                run_research_onvif(model_counts, DATA_DIR)
                print("Research complete.")
    else:
        return

    # Regenerate research sheet to reflect any updates from research
    print(f"\nRegenerating research sheet -> {output_path}")
    generate_research_sheet(model_counts, DATA_DIR, output_path)
    print("Done.")
    if args.open:
        subprocess.run(["open", str(output_path)])


if __name__ == "__main__":
    main()
