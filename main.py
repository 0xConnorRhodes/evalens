import argparse

import argcomplete

from modules.bom import cmd_bom
from modules.config import load_config
from modules.research import cmd_research
from modules.review import cmd_review


def main():
    cfg = load_config()
    default_specs = ",".join(cfg.get("research", {}).get("default_specs", []))

    parser = argparse.ArgumentParser(prog="camdb")
    subparsers = parser.add_subparsers(dest="command")

    research_parser = subparsers.add_parser(
        "research", help="Research camera specs from a spreadsheet"
    )
    research_parser.add_argument(
        "--spec",
        default=default_specs,
        help="Specs to research, comma-separated (default: from config)",
    )
    research_parser.add_argument(
        "--manufacturer",
        help="Filter by manufacturer key(s), comma-separated (e.g. arecont,axis)",
    )
    research_parser.add_argument(
        "-d",
        "--dry-run",
        action="store_true",
        help="Show what would be changed without writing to the database",
    )
    research_parser.add_argument(
        "spreadsheets", nargs="+", help="Path to spreadsheet file(s) (supports globs)"
    )

    bom_parser = subparsers.add_parser(
        "bom", help="Generate a camera summary CSV from a BOM spreadsheet"
    )
    bom_parser.add_argument("input_file", help="Path to CSV or XLSX file")
    bom_parser.add_argument(
        "--output",
        "-o",
        default="camera_summary.csv",
        help="Output CSV path (default: camera_summary.csv)",
    )
    bom_parser.add_argument(
        "--rrman",
        "-r",
        help="Replace manufacturers with Verkada equivalents, comma-separated (e.g. arecont,axis), or 'all' for all manufacturers",
    )
    bom_parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open the generated spreadsheet after creation",
    )

    review_parser = subparsers.add_parser(
        "review", help="Audit cameras marked for review"
    )
    review_parser.add_argument(
        "-v",
        action="store_true",
        help="Review from camdb.verkada instead of camdb.third_party",
    )

    argcomplete.autocomplete(parser)

    args = parser.parse_args()

    if args.command == "research":
        cmd_research(args)
    elif args.command == "bom":
        cmd_bom(args)
    elif args.command == "review":
        cmd_review(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
