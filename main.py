import argparse

import argcomplete

from modules.bom import cmd_bom
from modules.compatibility_report import cmd_compatibility_report
from modules.ccq_report import cmd_ccq_report
from modules.config import load_config
from modules.equivalents import cmd_equivalents
from modules.filter import cmd_filter
from modules.hcl import cmd_hcl_sync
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
        "spreadsheets",
        nargs="*",
        help="Path to spreadsheet file(s) (supports globs)",
    )
    research_parser.add_argument(
        "--clear",
        action="store_true",
        help="Clear research status from all tagged cameras (no spreadsheets needed)",
    )

    bom_parser = subparsers.add_parser(
        "bom", help="Generate a camera summary spreadsheet from BOM spreadsheet(s)"
    )
    bom_parser.add_argument(
        "input_path",
        help="Path to a single XLSX file or a folder of XLSX files",
    )
    bom_parser.add_argument(
        "--output",
        "-o",
        default=None,
        help="Output path (only used for single file mode; default: <input_name>.xlsx)",
    )
    bom_parser.add_argument(
        "--rrman",
        "-r",
        help="Replace manufacturers with Verkada equivalents, comma-separated (e.g. arecont,axis), or 'all' for all manufacturers",
    )
    bom_parser.add_argument(
        "--encoder",
        type=float,
        help="Megapixels to use as resolution for all encoder devices",
    )
    bom_parser.add_argument(
        "--missing",
        type=float,
        help="Megapixels to assume for cameras where model info is missing",
    )
    bom_parser.add_argument(
        "--count-method",
        choices=["rows", "column"],
        default=None,
        help=(
            "How to determine item counts: 'rows' counts one item per data row; "
            "'column' sums a count column (default: prompt)"
        ),
    )
    bom_parser.add_argument(
        "--count-column",
        type=int,
        default=None,
        metavar="N",
        help=(
            "1-indexed column number holding per-row item counts "
            "(used with --count-method column; default: prompt)"
        ),
    )
    bom_parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open the generated spreadsheet after creation",
    )

    compat_parser = subparsers.add_parser(
        "compatibility-report",
        help="Generate a camera compatibility summary spreadsheet from BOM spreadsheet(s)",
    )
    compat_parser.add_argument(
        "input_path",
        help="Path to a single XLSX file or a folder of XLSX files",
    )
    compat_parser.add_argument(
        "--output",
        "-o",
        default=None,
        help="Output path (only used for single file mode; default: compatibility_report.xlsx)",
    )
    compat_parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open the generated spreadsheet after creation",
    )

    ccq_parser = subparsers.add_parser(
        "ccq-report",
        help="Generate a Command Connector Qualification (CCQ) form inventory sheet",
    )
    ccq_parser.add_argument("input_path", help="Path to an XLSX/CSV inventory file")
    ccq_parser.add_argument(
        "--output",
        "-o",
        default=None,
        help="Output path (default: ccq_report.xlsx)",
    )
    ccq_parser.add_argument(
        "--count-method",
        choices=["rows", "column"],
        default=None,
        help=(
            "How to determine item counts: 'rows' counts one item per data row; "
            "'column' sums a count column (default: prompt)"
        ),
    )
    ccq_parser.add_argument(
        "--count-column",
        type=int,
        default=None,
        metavar="N",
        help="1-indexed column number holding per-row item counts",
    )
    ccq_parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open the generated spreadsheet after creation",
    )

    equiv_parser = subparsers.add_parser(
        "equivalents",
        help="Generate a spreadsheet of third-party camera models and their closest Verkada equivalent",
    )
    equiv_parser.add_argument(
        "input_path",
        help="Path to a single XLSX file or a folder of XLSX files",
    )
    equiv_parser.add_argument(
        "--output",
        "-o",
        default=None,
        help="Output path (only used for single file mode; default: equivalents_report.xlsx)",
    )
    equiv_parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open the generated spreadsheet after creation",
    )

    filter_parser = subparsers.add_parser(
        "filter", help="Filter spreadsheet rows by spec criteria (CouchDB Mango selector)"
    )
    filter_parser.add_argument(
        "--match",
        required=True,
        help='Mango selector as JSON (e.g. \'{"environment": "outdoor"}\', \'{"resolution.megapixels": {"$gte": 4}}\'); use "(?i)" for case-insensitive $regex',
    )
    filter_parser.add_argument(
        "--out",
        default=None,
        help="Output directory (default: ./filtered/)",
    )
    filter_parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open the output directory after filtering",
    )
    filter_parser.add_argument(
        "spreadsheets", nargs="+", help="Path to spreadsheet file(s) (supports globs)"
    )

    review_parser = subparsers.add_parser(
        "review", help="Audit cameras marked for review"
    )
    review_parser.add_argument(
        "-v",
        action="store_true",
        help="Review from camdb.verkada instead of camdb.third_party",
    )

    hcl_parser = subparsers.add_parser(
        "hcl-sync",
        help="Download the latest Verkada HCL and update third_party.verkada_hcl",
    )
    hcl_parser.add_argument(
        "--manufacturer",
        help="Only sync these manufacturer keys, comma-separated (e.g. arecont,axis)",
    )
    hcl_parser.add_argument(
        "-d",
        "--dry-run",
        action="store_true",
        help="Show what would be changed without writing to the database",
    )

    argcomplete.autocomplete(parser)

    args = parser.parse_args()

    if args.command == "research":
        if args.clear and args.spreadsheets:
            research_parser.error("--clear takes no spreadsheets")
        if not args.clear and not args.spreadsheets:
            research_parser.error("the following arguments are required: spreadsheets")
        cmd_research(args)
    elif args.command == "bom":
        cmd_bom(args)
    elif args.command == "compatibility-report":
        cmd_compatibility_report(args)
    elif args.command == "ccq-report":
        cmd_ccq_report(args)
    elif args.command == "equivalents":
        cmd_equivalents(args)
    elif args.command == "filter":
        cmd_filter(args)
    elif args.command == "review":
        cmd_review(args)
    elif args.command == "hcl-sync":
        cmd_hcl_sync(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
